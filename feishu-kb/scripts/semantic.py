"""本机向量检索、段落增量计算和跨笔记关联。"""

import base64
import hashlib
import os
import re
import sys
from collections import Counter
from functools import lru_cache

from archive import ROOT, load
from read import PAGES

sys.path.insert(0, str(ROOT / "packages"))
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np
import onnxruntime as ort

FILES = {
    "model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}


# 使用本地固定版本模型，校验通过后再交给推理引擎。
@lru_cache(maxsize=1)
def model():
    for filename, expected in FILES.items():
        path = ROOT / filename
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f"请运行 setup.ps1 安装或修复 {filename}")
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(str(ROOT / "tokenizer.json"))
    tokenizer.enable_padding()
    tokenizer.enable_truncation(max_length=512)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    session = ort.InferenceSession(str(ROOT / "model_quantized.onnx"), options,
                                   providers=["CPUExecutionProvider"])
    return tokenizer, session


# 取首个标记的归一化向量，按长度组批减少补齐开销。
def encode(sentences):
    tokenizer, session = model()
    result = np.empty((len(sentences), 512), dtype=np.float32)
    order = sorted(range(len(sentences)), key=lambda i: len(sentences[i]))
    for start in range(0, len(order), 16):
        ids = order[start:start + 16]
        batch = tokenizer.encode_batch([sentences[i] for i in ids])
        tokens = np.array([e.ids for e in batch], dtype=np.int64)
        mask = np.array([e.attention_mask for e in batch], dtype=np.int64)
        result[ids] = session.run(None, {"input_ids": tokens, "attention_mask": mask,
                                         "token_type_ids": np.zeros_like(tokens)})[0][:, 0]
    return result / np.maximum(np.linalg.norm(result, axis=1, keepdims=True), 1e-9)


# 保留标题路径和月记日期。长段重叠切分，避免把相邻日期混为一段。
def paragraphs(content, title):
    headings = {}
    for line in content.splitlines():
        line = re.sub(r"!?\[([^\]]*)\]\([^)]+\)", r"\1", line)
        line = re.sub(r"https?://\S+|<[^>]+>|\*\*|^\s*[-*+]\s+", "", line).strip()
        match = re.match(r"^(#{1,9})\s+(.+)", line)
        if match:
            level = len(match[1])
            headings = {k: v for k, v in headings.items() if k < level}
            headings[level] = match[2]
            continue
        if not re.search(r"[\w]", line):
            continue
        section = " / ".join(h for h in headings.values() if h != title)
        while line:
            yield section, line[:320]
            line = line[280:] if len(line) > 320 else ""


# 向量只由标题、章节和段落决定，修订月记时可以复用旧段。
def passage(meta, section, text):
    return f"{meta['title'][:60]} {section[-70:]}\n{text}"


# 从上次加密快照复用未变向量，保留新增段落的位置供后续提炼。
def build(directory, docs, previous):
    rows, pending, pending_ids, vectors, added = [], [], [], [], []
    old = {tuple(r): i for i, r in enumerate(previous.get("rows", []))}
    old_vectors = matrix(previous)
    for uid, meta in docs.items():
        note = load(directory / (uid + ".note"))
        parts = list(paragraphs(note["content"], meta["title"]))
        if not any(text.startswith("知识记录 ") for _, text in parts):
            parts = list(dict.fromkeys(parts))
        # 仅有标题的目录页、表格和附件仍然可以按标题找回。
        for section, text in parts or [("", "")]:
            item = (uid, section, text)
            pos = old.get(item)
            if pos is None or previous["docs"][uid]["title"] != meta["title"]:
                pending_ids.append(len(rows))
                pending.append(passage(meta, section, text))
                vectors.append(None)
                if pos is None and text:
                    added.append(len(rows))
            else:
                vectors.append(old_vectors[pos])
            rows.append(item)
    if not rows:
        raise RuntimeError("没有可用段落，保留旧索引。")
    print(f"索引条目 {len(rows)}，需计算向量 {len(pending)}", flush=True)
    if pending:
        for i, vector in zip(pending_ids, encode(pending)):
            vectors[i] = vector
    packed = base64.b64encode(np.asarray(vectors, dtype=np.float16).tobytes()).decode()
    return {"docs": docs, "rows": rows, "vectors": packed}, added


# 本地快照以半精度存储，比较时恢复为单精度。
def matrix(index):
    return np.frombuffer(base64.b64decode(index.get("vectors", "")), dtype=np.float16).reshape(-1, 512).astype(np.float32)


# 从带来源的追加记录中找出同一专题最近一次反馈，避免只召回旧猜想。
def latest_evidence(rows):
    latest, status, reason, previous = {}, "", "", None
    for uid, section, text in rows:
        group = (uid, section)
        if group != previous:
            status, reason, previous = "", "", group
        if text.startswith("验证状态｜"):
            status = text
        elif text.startswith("更正原因｜"):
            reason = text
        elif re.match(r"来源｜\d{4}-\d{2}-\d{2} · 本机会话 .+ · 专题 ", text):
            if text[3:13] >= latest.get(group, ("",))[0]:
                latest[group] = (text[3:13], " ".join(filter(None, (status, reason, text))))
            status, reason = "", ""
        elif text.startswith("知识记录 "):
            status, reason = "", ""
    return latest


# 在全部段落上计算语义相似度，保留直接命中的专有名词。
def matches(index, query, count):
    q = encode([query, "为这个句子生成表示以用于检索相关文章：" + query]).mean(axis=0)
    scores = matrix(index) @ q
    terms = {query[i:i+2].casefold() for i in range(len(query)-1)}
    hits = []
    for i, (uid, section, text) in enumerate(index["rows"]):
        source = passage(index["docs"][uid], section, text).casefold()
        hits.append([term for term in terms if term in source])
        if query.casefold() in source:
            scores[i] += 0.06
        if not text:
            scores[i] -= 0.035
    # 稀有词（如项目缩写）权重大于常见字词，同时保留完全不同说法的结果。
    frequencies = Counter(term for row in hits for term in row)
    for i, row in enumerate(hits):
        scores[i] += min(0.15, 0.012 * sum(np.log(len(hits) / frequencies[t]) for t in row))
    latest = latest_evidence(index["rows"])
    for i in np.argsort(-scores):
        uid, section, text = index["rows"][i]
        if (uid, section) in latest and text.startswith(("知识记录 ", "来源｜")):
            continue
        if (uid, section) in latest:
            evidence = latest[uid, section][1]
            text = ("" if text in evidence else text + "\n") + "最近记录｜" + evidence
        yield index["docs"][uid], section, text
        count -= 1
        if count == 0:
            break


# 从新增段落选择有内容的原句，查找另一篇笔记里语义相近的证据。
def extract(index, added):
    docs, rows, vectors = index["docs"], index["rows"], matrix(index)
    valid = np.array([len(t) >= 14 and not t.startswith(("来源｜", "知识记录 "))
                      and docs[u]["title"] not in PAGES and "验收｜虚构样例" not in docs[u]["title"]
                      for u, _, t in rows])
    sources = np.array([r[0] for r in rows])
    ranked = sorted((i for i in added if valid[i]),
                    key=lambda i: (int(docs[rows[i][0]]["edited"]),
                                   bool(re.search("原因|因此|发现|解决|改成|验证|注意|导致|复盘|问题", rows[i][2])),
                                   min(len(rows[i][2]), 85)),
                    reverse=True)
    picked, result = set(), []
    for i in ranked:
        uid, section, text = rows[i]
        if (uid, section) in picked:
            continue
        scores = vectors @ vectors[i]
        scores[~valid | (sources == uid)] = -1
        j = int(scores.argmax())
        related = rows[j][0] if scores[j] >= 0.69 else None
        result.append(dict(uid=uid, section=section, text=text, related=related,
                           evidence=rows[j][2] if related else "", score=float(scores[j])))
        picked.add((uid, section))
    return result
