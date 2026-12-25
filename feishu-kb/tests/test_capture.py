"""仅使用模拟会话、私人目录和版本冲突，不联网。"""

import io
import json
import sys
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import capture as c
import notes
import semantic
from demo import simulate
from turns import extract


class CaptureTests(unittest.TestCase):
    # 每个测试使用独立的授权项目和模拟状态。
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.project = str(self.home / "测试")
        self.rules = c.rules_from(c.BASE / "rules.example.json")
        self.rules.update(projects=[self.project], since="2026-12-20", auto=["技术"])
        self.rows = json.loads((c.BASE / "examples.json").read_text(encoding="utf-8-sig"))
        self.state, self.counts = c.empty(), Counter()
        self.sample = self.rows[0]
        self.note = extract(self.sample["user"], self.sample["answer"])

    # 以当前对话的真实入口构造待确认稿。
    def queue(self):
        c.draft(self.state, self.rules, self.sample["session"],
                dict(date=self.sample["date"], source=self.sample["user"], note=self.note))
        return next(iter(self.state["pending"]))

    # 禁止未授权项目、已排除会话和未开放的历史访问，验证跨天及原样复跑。
    def test_incremental(self):
        simulate(self.home, self.project, self.rows[:-1])
        simulate(self.home, self.project + "2", [dict(self.sample, session="other")])
        simulate(self.home, self.project, [dict(self.sample, session="excluded")])
        self.rules["exclude_sessions"] = ["excluded"]
        with patch("capture.read_turns", wraps=c.read_turns) as read, patch("notes.feishu") as remote:
            c.scan(self.state, self.rules, self.home, self.counts)
            self.assertEqual(read.call_count, 7)
            self.assertEqual(self.counts, {"预备自动保存": 1, "待确认": 2, "跳过": 4})
            self.assertNotIn("客户", str(self.state))
            self.assertNotIn("工具输出", str(self.state))
            simulate(self.home, self.project, self.rows[-1:])
            c.scan(self.state, self.rules, self.home, self.counts)
            self.assertEqual(self.counts["待确认"], 3)
            self.assertIn("20 px", str(self.state))
            c.scan(self.state, self.rules, self.home, self.counts)
            self.assertEqual(len(self.state["pending"]), 4)
            remote.assert_not_called()
        with patch("capture.sources") as src:
            c.scan(self.state, dict(self.rules, projects=[]), self.home, self.counts)
            src.assert_not_called()

    # 中断时留着不完整轮次，补齐后只采集一次，后续拒绝时撤销候选。
    def test_partial_and_optout(self):
        simulate(self.home, self.project, [self.sample])
        path = next((self.home / "sessions").glob("*.jsonl"))
        raw = path.read_bytes()
        path.write_bytes(raw[:-7])
        c.scan(self.state, self.rules, self.home, self.counts)
        self.assertFalse(self.state["pending"])
        path.write_bytes(raw)
        c.scan(self.state, self.rules, self.home, self.counts)
        self.assertEqual(len(self.state["pending"]), 1)
        simulate(self.home, self.project, [dict(self.sample, user="这次对话不要记录")])
        c.scan(self.state, self.rules, self.home, self.counts)
        self.assertFalse(self.state["pending"])
        self.assertIn(self.sample["session"], self.state["excluded"])

    # 只记方法和拒绝都不能在每日采集时重新扩写。
    def test_choices(self):
        for decision in ("跳过", "只记方法", "保存"):
            self.state = c.empty()
            uid = self.queue()
            with patch("capture.append", return_value=("url", "新增")) as send:
                c.choose(self.state, self.rules, uid, decision, self.counts, lambda: None)
                if decision == "跳过":
                    send.assert_not_called()
                if decision == "只记方法":
                    self.assertEqual(set(send.call_args.args[0]["note"]), {"topic", "category", "排查方法"})
                simulate(self.home, self.project, [self.sample])
                c.scan(self.state, self.rules, self.home, self.counts)
                self.assertFalse(self.state["pending"])

    # 校验引用和敏感字段，确认猜测不会被当成实测。
    def test_guards(self):
        data = dict(source="保留这一句", note=dict(category="技术", topic="记录", 原话="保留这句"))
        with self.assertRaises(ValueError):
            c.draft(self.state, self.rules, "sid", data)
        data["note"]["原话"] = "保留这一句"
        c.draft(self.state, self.rules, "sid", data)
        with self.assertRaises(ValueError):
            c.validate(dict(self.note, 现象="保密资料"), self.rules)
        self.assertFalse(c.automatic(dict(self.note, 验证状态="用户反馈｜还未实测"), self.rules))

    # 用实际本机模型换种说法检索，命中旧方法时也要看到最新实测和出处。
    @unittest.skipUnless(all((semantic.ROOT / f).exists() for f in semantic.FILES), "尚未安装本机模型")
    def test_recall(self):
        docs = {"a": dict(title="虚构方向实验", url="https://example.feishu.cn/wiki/a"),
                "b": dict(title="曝光实验", url="https://example.feishu.cn/wiki/b")}
        content = {"a": "", "b": "固定光源，改变曝光时间，测量图像灰度。"}
        for row in (self.rows[0], self.rows[-1]):
            item = dict(sid=row["session"], date=row["date"], note=extract(row["user"], row["answer"]))
            content["a"] += "## " + "\n".join(notes.lines(item)) + "\n"
        with patch("semantic.load", side_effect=lambda p: {"content": content[p.stem]}):
            index, _ = semantic.build(self.home, docs, {})
        result = next(semantic.matches(index, "相机里物体往右，平台该朝哪边走？", 1))
        self.assertEqual(result[0]["url"], docs["a"]["url"])
        self.assertIn("20 px", result[2])
        self.assertIn("Y 轴还没测", result[2])
        self.assertIn("2026-12-22", result[2])
        self.assertIn("demo-calibration", result[2])

    # 空白默认配置不会查历史、联网或允许任何自动发布。
    def test_defaults(self):
        rules = c.rules_from(c.BASE / "rules.example.json")
        self.assertFalse(rules["auto"] or rules["projects"] or rules["publish_map"])
        with patch("capture.sources") as src, patch("capture.append") as send:
            c.daily(self.state, rules, True, Counter(), lambda: None)
            src.assert_not_called()
            send.assert_not_called()

    # 同一来源重复请求时给出之前的链接，不生成第二个候选。
    def test_saved_link(self):
        uid = self.queue()
        c.finish(self.state, uid, self.state["pending"][uid], "saved-link")
        self.assertEqual(c.enqueue(self.state, self.rules, self.sample["session"], self.sample["date"],
                                   self.sample["user"], self.note), ("跳过", "saved-link"))
        self.assertFalse(self.state["pending"])

    # 用临时规则和模拟存储贯通当前会话的命令行流程，不访问真实队列或远端。
    def test_current_chat_cli(self):
        state = self.home / "state.dat"
        state.touch()
        draft = dict(source=self.sample["user"], note=self.note)
        with patch.object(c, "DIR", self.home), patch.object(c, "STATE", state), \
             patch.object(c, "RULES", c.BASE / "rules.example.json"), \
             patch.dict(c.os.environ, CODEX_THREAD_ID="test-thread"), \
             patch("capture.load", return_value=self.state), patch("capture.save"), \
             patch("capture.append", return_value=("saved-url", "新增")) as write, \
             patch("kb.sync") as sync, patch("capture.sources") as history:
            with patch.object(sys, "stdin", io.StringIO(json.dumps(draft))), \
                 patch.object(sys, "argv", ["capture.py", "draft"]):
                c.main()
            write.assert_not_called()
            uid = next(iter(self.state["pending"]))
            with patch.object(sys, "argv", ["capture.py", "choose", uid, "只记方法"]):
                c.main()
                c.main()
            history.assert_not_called()
            sync.assert_called_once_with(False)
            self.assertEqual(write.call_count, 1)
            self.assertEqual(notes.fields(write.call_args.args[0]["note"]), [("排查方法", self.note["排查方法"])])
            self.assertEqual(self.state["done"][uid], "saved-url")

    # 核对实际生成的追加命令、正文转义、原文保留和写后去重。
    def test_append_and_repeat(self):
        self.note["排查方法"] = "比较 A < B & B > C。"
        item = self.state["pending"][self.queue()]
        doc = dict(revision_id=5, content="<title>测试</title><p>保留原文</p>")
        writes = []

        # 模拟按版本追加并在回读时保留原有段落。
        def remote(*args, body=None):
            if body is not None:
                self.assertEqual(args[args.index("--revision-id") + 1], "5")
                self.assertEqual(args[args.index("--command") + 1], "append")
                doc["content"] += body
                doc["revision_id"] += 1
                writes.append(body)
            return {"document": doc}

        with patch("notes.destination", return_value=("url", "测试")), patch("notes.feishu", side_effect=remote):
            self.assertEqual(notes.append(item.copy(), [], lambda: None), ("url", "新增"))
            self.assertEqual(notes.append(item.copy(), [], lambda: None), ("url", "跳过"))
            self.assertEqual(notes.append(dict(item, sid="other"), [], lambda: None), ("url", "跳过"))
            doc["content"] = doc["content"].replace("比较", "人工修订")
            with self.assertRaises(ValueError):
                notes.append(item, [], lambda: None)
        self.assertEqual(len(writes), 1)
        self.assertIn("&amp;", writes[0])
        self.assertIn("保留原文", doc["content"])

    # 日期边界按北京时间计算，修改授权后旧候选不再自动提交。
    def test_authorization_and_dates(self):
        from turns import day
        self.assertEqual(day("2026-12-19T16:00:00Z"), "2026-12-20")
        simulate(self.home, self.project, [dict(self.sample, date="2026-12-19"), self.rows[1]])
        c.scan(self.state, self.rules, self.home, self.counts)
        self.assertEqual(self.counts, {"预备自动保存": 1})
        self.rules["auto"] = []
        with patch("capture.HOME", self.home), patch("capture.append") as send:
            c.daily(self.state, self.rules, True, Counter(), lambda: None)
            send.assert_not_called()

    # 断网或版本冲突后先回读，既不覆盖人工变更也不重复追加。
    def test_recovery(self):
        item = self.state["pending"][self.queue()]
        before = ["手工内容"]
        expected = notes.lines(item)
        with patch("notes.destination", return_value=("url", "title")), \
             patch("notes.fetch", side_effect=[("10", before), ("11", before + ["编辑"]),
                                                ("12", before + expected)]), \
             patch("notes.feishu", side_effect=RuntimeError("断网")) as write:
            with self.assertRaises(RuntimeError):
                notes.append(item, [], lambda: None)
            self.assertIn("10", write.call_args.args)
            with self.assertRaises(ValueError):
                notes.append(item, [], lambda: None)
            self.assertEqual(notes.append(item, [], lambda: None), ("url", "新增"))
            self.assertEqual(write.call_count, 1)

    # 检查目录归属、快捷方式及同名歧义。
    def test_private_only(self):
        space = dict(space_id="one", visibility="private", space_type="my_library")
        node = dict(title="测试", space_id="one", node_type="origin", obj_type="docx", node_token="n")
        with patch("notes.feishu", return_value={"space": space}):
            for rows in ([], [node, node], [dict(node, space_id="two")], [dict(node, node_type="shortcut")]):
                with patch("notes.children", return_value=rows), self.assertRaises(ValueError):
                    notes.destination(["测试"], "专题")
            space["visibility"] = "public"
            with self.assertRaises(ValueError):
                notes.destination(["测试"], "专题")

    # 自动写入仅限已获准的实测类别，同步失败只重试同步，复盘同专题计一次。
    def test_daily_and_sync(self):
        simulate(self.home, self.project, self.rows)
        with patch("capture.HOME", self.home), patch("capture.append", return_value=("url", "新增")) as send, \
             patch("kb.sync", side_effect=[RuntimeError("离线"), None]) as sync:
            c.daily(self.state, self.rules, False, self.counts, lambda: None)
            send.assert_not_called()
            c.daily(self.state, self.rules, True, Counter(), lambda: None)
            self.assertEqual(send.call_count, 1)
            c.refresh(self.state, self.rules, self.counts, lambda: None)
            self.assertTrue(self.state["sync"])
            c.refresh(self.state, self.rules, self.counts, lambda: None)
            self.assertFalse(self.state["sync"])
            self.assertEqual(sync.call_count, 2)
            self.assertEqual(send.call_count, 1)
            for uid, item in list(self.state["pending"].items()):
                if item["note"]["category"] == "技术":
                    c.finish(self.state, uid, item, "link")
            with redirect_stdout(io.StringIO()) as out:
                c.review(self.state, "2026-12-20", "2026-12-22")
            self.assertEqual(out.getvalue().count("link"), 1)
            self.assertIn("2026-12-22", out.getvalue())
