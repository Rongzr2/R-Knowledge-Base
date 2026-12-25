"""离线回归测试。只用合成文本，远端写操作全部模拟。"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import kb
import archive
import map_update
import semantic
import numpy as np


# 构造没有真实用户数据的文档描述。
def meta(title, token):
    return dict(title=title, url="https://example.feishu.cn/docx/" + token,
                kind="DOCX", edited="10")


class KnowledgeTests(unittest.TestCase):
    # 搜索漏项只补同一私人目录中已登记的原文，不能带回删除、跨库或未授权的页面。
    def test_saved_topics(self):
        directory = Path(archive.key("private"))
        event = dict(space=directory.name, parent="series")
        tokens = ["found", "absent", "deleted", "moved", "shortcut", "other"]
        events = {t: dict(event, url="https://www.feishu.cn/wiki/" + t) for t in tokens}
        events["old"] = dict(url="old")
        events["foreign"] = dict(event, space="another", parent="other", url="other")
        node = dict(title="原文", parent_node_token="series", node_type="origin",
                    obj_type="docx", space_id="private", obj_edit_time=12)
        rows = [dict(node, node_token=t) for t in ("absent", "found", "unregistered")]
        rows += [dict(node, node_token="moved", parent_node_token="elsewhere"),
                 dict(node, node_token="shortcut", node_type="shortcut"),
                 dict(node, node_token="other", space_id="team")]
        docs = {archive.key("found"): meta("已有", "found")}
        with patch.object(Path, "exists", return_value=True), patch("archive.load", return_value={"events": events}), \
             patch("archive.children", return_value=rows) as listing:
            archive.include_saved_topics(directory, docs)
            listing.assert_called_once_with("series")
        self.assertEqual(set(docs), {archive.key("found"), archive.key("absent")})
        self.assertEqual(docs[archive.key("found")]["title"], "已有")
        self.assertEqual(docs[archive.key("absent")]["edited"], "12")

    # 保证长段完整切分、同名标题随月份归属并排除链接。
    def test_split(self):
        parts = list(semantic.paragraphs("# 月记\n## 1201\n" + "球" * 550 +
                                         "\n## 1202\n[笔记](https://example.com/)", "月记"))
        self.assertEqual([p[0] for p in parts], ["1201", "1201", "1202"])
        self.assertEqual(parts[-1][1], "笔记")
        self.assertEqual("".join([parts[0][1][:280], parts[1][1]]), "球" * 550)

    # 追加一段只算一条向量，变化仅出现一次，相关证据删除后不能留在结果里。
    def test_incremental(self):
        docs = {"a": meta("运动", "a"), "b": meta("训练", "b")}
        notes = {"a": "## 1201\n练习接发球之后的站位和启动速度。", "b": "今天练羽毛球双打时的补位与后场回位。"}
        with patch("semantic.load", side_effect=lambda p: {"content": notes[p.stem]}), \
             patch("semantic.encode", side_effect=lambda s: np.ones((len(s), 512))/np.sqrt(512)) as enc:
            old, added = semantic.build(Path("."), docs, {})
            notes["a"] += "\n## 1202\n训练后记住双打搭档移动时需要主动补位。"
            new, added = semantic.build(Path("."), docs, old)
            self.assertEqual(len(enc.call_args.args[0]), 1)
            highlights, count = kb.highlights(new, added, [])
            self.assertEqual((count, highlights[0]["related"]), (1, "b"))
            _, added = semantic.build(Path("."), docs, new)
            self.assertEqual(added, [])
            self.assertEqual(enc.call_count, 2)
            del docs["b"]
            reduced, added = semantic.build(Path("."), docs, new)
            self.assertIsNone(kb.highlights(reduced, added, highlights)[0][0]["related"])

    # 首次只追加，重复执行零写入，新增资料只替换原先创建的块。
    def test_only_auto_region(self):
        index = {"docs": {"a": meta("A & B", "a")}, "rows": [["a", "", "测试"]], "highlights": []}
        original = '<title>知识地图</title><p id="manual">个人编辑</p>'
        state = {"block": "", "writes": []}

        # 仿真版本号和指定块 ID，避免测试访问飞书。
        def fake(*args, body=None):
            if body is None:
                return {"document": {"revision_id": 13, "content": original + state["block"]}}
            op = args[args.index("--command") + 1]
            self.assertEqual(args[args.index("--revision-id") + 1], "13")
            if op == "block_replace":
                self.assertEqual(args[args.index("--block-id") + 1], "managed")
            state["writes"].append(op)
            state["block"] = body.replace("<callout ", '<callout id="managed" ')

        with patch("map_update.feishu", side_effect=fake):
            signature, _ = map_update.publish("map", index, "")
            map_update.publish("map", index, signature)
            index["docs"]["b"] = meta("新文档", "b")
            signature, _ = map_update.publish("map", index, signature)
            state["block"] = state["block"].replace("新文档", "手工修改")
            with self.assertRaises(RuntimeError):
                map_update.publish("map", index, signature)
            self.assertEqual(state["writes"], ["append", "block_replace"])


if __name__ == "__main__":
    unittest.main()
