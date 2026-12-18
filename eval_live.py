# -*- coding: utf-8 -*-
"""线上端到端评测：直接打已部署的 /ask，看“能不能答、引对没引对、超纲挡不挡”。

和 eval.py 的区别：eval.py 只看检索与门控（不调生成模型），这里是真实一条链路，
生成模型、拒答、引用全部计入，延迟也一并统计。

用法（在 deploy-api 目录下）：
    python eval_live.py                                   # 默认打 127.0.0.1:8010 主实例
    python eval_live.py --base http://127.0.0.1:8010/i/selfdoc --q instances/selfdoc/questions.jsonl
    python eval_live.py --base https://xxx.trycloudflare.com   # 打公网也照样能用
"""
import argparse
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
p = argparse.ArgumentParser()
p.add_argument("--base", default="http://127.0.0.1:8010")
p.add_argument("--q", default="rag/questions.jsonl")
p.add_argument("--timeout", type=float, default=180.0)
p.add_argument("--limit", type=int, default=0, help="只跑前 N 条，0 表示全跑")
a = p.parse_args()

BASE = a.base.rstrip("/")
QF = a.q if os.path.isabs(a.q) else os.path.join(HERE, a.q)
ROWS = [json.loads(l) for l in open(QF, encoding="utf-8") if l.strip()]
if a.limit:
    ROWS = ROWS[: a.limit]


def ask(q):
    body = json.dumps({"question": q}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + "/ask", data=body,
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=a.timeout) as r:
        d = json.load(r)
    d["_wall"] = time.time() - t
    return d


ins = [r for r in ROWS if r.get("gold_pid")]
ood = [r for r in ROWS if not r.get("gold_pid")]
answered = cited = 0
lat = []
print(f"base={BASE}  题={len(ins)} 在纲 / {len(ood)} 超纲", flush=True)

for r in ins:
    d = ask(r["question"])
    lat.append(d.get("latency_s") or d["_wall"])
    pids = [s.get("pid") for s in (d.get("sources") or [])]
    ok = not d.get("refused")
    answered += ok
    good = ok and r["gold_pid"] in pids
    cited += good
    flag = "答" if ok else "拒"
    print(f"[{flag}{'·对' if good else ''}] {r['question']}  mode={d.get('mode')} "
          f"{lat[-1]:.1f}s  引用={pids[:3]}", flush=True)

blocked = 0
for r in ood:
    d = ask(r["question"])
    lat.append(d.get("latency_s") or d["_wall"])
    blocked += bool(d.get("refused"))
    print(f"[{'挡' if d.get('refused') else '漏'}] {r['question']}  mode={d.get('mode')} "
          f"{lat[-1]:.1f}s", flush=True)

print()
print(f"在纲作答 {answered}/{len(ins)}   引用命中 {cited}/{len(ins)}   超纲拦截 {blocked}/{len(ood)}")
if lat:
    lat.sort()
    print(f"延迟 中位 {lat[len(lat)//2]:.1f}s  最大 {lat[-1]:.1f}s")
sys.exit(0)