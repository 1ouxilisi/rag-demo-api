# -*- coding: utf-8 -*-
"""门控阈值标定：扫 DENSE_TH，看"在纲放行"与"超纲拦截"怎么互相牺牲。

用法（在 deploy-api 目录下）：
    python sweep_gate.py

前提：EMB_* 已配置、rag/doc_vec.f32 已生成（先跑一次 eval.py 或正常启动服务）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app  # noqa: E402

QFILE = app._path(app.CFG.get("questions") or "rag/questions.jsonl")
ROWS = [json.loads(l) for l in open(QFILE, encoding="utf-8") if l.strip()]
INS = [r for r in ROWS if r["gold_pid"]]
OOD = [r for r in ROWS if not r["gold_pid"]]


def scores():
    """每个问题的 (max_bm25, max_dense, top1 覆盖率)，一次算完复用。"""
    if not app.wait_dense(600):
        raise SystemExit("向量还没就绪，先跑 eval.py 或启动服务把手动缓存建出来")
    out = []
    texts = [r["question"] for r in ROWS]
    vecs = app.embed_texts(texts)
    for r, qv in zip(ROWS, vecs):
        b = app.bm25(r["question"])
        d = app._cos(qv)
        top1 = app.retrieve(r["question"], qv, k=1, b=b)[0][0]["text"]
        out.append((max(b), max(d), app.idf_cov(r["question"], top1)))
    return out


S = scores()
ins = S[:len(INS)]
ood = S[len(INS):]

print(f"在纲 {len(ins)}  超纲 {len(ood)}   BM25_TH={app.BM25_TH}")
print(f"{'DENSE_TH':>9} {'在纲放行':>10} {'超纲拦截':>10}")
best = None
th = 0.30
while th <= 0.7001:
    ip = sum(1 for b, d, _ in ins if not (b < app.BM25_TH and d < th))
    ob = sum(1 for b, d, _ in ood if (b < app.BM25_TH and d < th))
    print(f"{th:9.2f} {ip:>7}/{len(ins):<3} {ob:>7}/{len(ood):<3}")
    # 目标：在纲几乎不掉（>=99%），把超纲拦到最高
    if ip >= len(ins) * 0.99:
        if best is None or ob > best[1]:
            best = (th, ob, ip)
    th = round(th + 0.02, 2)

if best:
    print(f"\n建议 DENSE_TH={best[0]:.2f}：在纲放行 {best[2]}/{len(ins)}，超纲拦截 {best[1]}/{len(ood)}")
else:
    print("\n没有阈值能在保住 99% 在纲放行的同时提升拦截，维持现网值")

# ---- 覆盖率门控：检索变好之后，top1 的 IDF 覆盖率能不能区分在纲/超纲 ----
print(f"\n{'COV_TH':>7} {'在纲放行':>10} {'超纲拦截':>10}")
best_cov = None
ct = 0.20
while ct <= 0.6001:
    ip = sum(1 for _, _, c in ins if c >= ct)
    ob = sum(1 for _, _, c in ood if c < ct)
    print(f"{ct:7.2f} {ip:>7}/{len(ins):<3} {ob:>7}/{len(ood):<3}")
    if ip >= len(ins) * 0.95 and (best_cov is None or ob > best_cov[1]):
        best_cov = (ct, ob, ip)
    ct = round(ct + 0.02, 2)

if best_cov:
    print(f"\n建议 EX_COV_TH={best_cov[0]:.2f}：在纲放行 {best_cov[2]}/{len(ins)}（≥95%），超纲拦截 {best_cov[1]}/{len(ood)}")