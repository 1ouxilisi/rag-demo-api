# -*- coding: utf-8 -*-
"""评测集回归：在 rag/questions.jsonl 上核对检索命中与超纲门控。

用法（在 deploy-api 目录下）：
    python eval.py

配了 EMB_* 会先等后台向量预热完成再评测（最多 600s）；
未配、预热失败或超时，则按纯 BM25 降级档评测，门控指标仅供参考。
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 评测只关心一个实例，不需要顺带把别的实例也挂进来（那是线上入口的事）。
os.environ.setdefault("EXTRA_INSTANCES", "")
import app  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
QFILE = app._path(app.CFG.get("questions") or "rag/questions.jsonl")
if not os.path.exists(QFILE):
    print(f"没有测试集：{QFILE}")
    print("先手动问 30–50 条，把 {\"question\", \"gold_pid\"} 逐行写进该文件再跑；超纲题 gold_pid 留空。")
    raise SystemExit(0)
ROWS = [json.loads(l) for l in open(QFILE, encoding="utf-8") if l.strip()]
INS = [r for r in ROWS if r["gold_pid"]]
OOD = [r for r in ROWS if not r["gold_pid"]]


def probe(q):
    """一次算好 BM25 与查询向量，避免同一问题重复打分。"""
    b = app.bm25(q)
    qv = app._query_vec(q)
    hits = [c["pid"] for c, _ in app.retrieve(q, qv, k=app.TOP_K, b=b)]
    return hits, app.gated(q, qv, b=b)


if app.DENSE_OK:
    print("等待向量预热（最多 600s）…", flush=True)
    if not app.wait_dense(600):
        err = app.health().get("dense_error") or "仍在加载"
        print(f"[提示] 预热未完成，按降级档评测：{err}", flush=True)

t0 = time.time()
t1 = t5 = in_pass = 0
for r in INS:
    hits, refuse = probe(r["question"])
    if r["gold_pid"] in hits:
        t5 += 1
        t1 += hits.index(r["gold_pid"]) == 0
    if not refuse:
        in_pass += 1

ood_block = sum(probe(r["question"])[1] for r in OOD)

print(f"instance={app.INSTANCE}  dense_configured={app.DENSE_OK}  dense_status={app.dense_status()}  "
      f"dim={app.VEC_DIM}  paragraphs={app.N}")
print(f"在纲 {len(INS)}：top1={t1}/{len(INS)}  top5={t5}/{len(INS)}  放行={in_pass}/{len(INS)}")
print(f"超纲 {len(OOD)}：拦截={ood_block}/{len(OOD)}")
print(f"耗时 {time.time() - t0:.1f}s")
if not app.dense_ok():
    print("提示：当前为纯 BM25 降级档，门控不可靠，配好 EMB_* 后再评估拒答指标。")

# EVAL_ASSERT=1 时给 CI 用：低于基线就红，不让检索质量悄悄退化。
if os.getenv("EVAL_ASSERT") == "1":
    min_top1 = int(os.getenv("MIN_TOP1", "0"))
    min_top5 = int(os.getenv("MIN_TOP5", "0"))
    ok = t1 >= min_top1 and t5 >= min_top5
    print(f"ASSERT top1>={min_top1} top5>={min_top5} -> {'pass' if ok else 'FAIL'}")
    sys.exit(0 if ok else 1)