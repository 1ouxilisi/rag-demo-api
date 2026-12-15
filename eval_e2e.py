# -*- coding: utf-8 -*-
"""端到端口径：把问题真的走一遍 /ask（含 LLM 与引用支撑校验），量"该答的答了、该拒的拒了"。

用法（服务已在 8010 跑着）：
    python eval_e2e.py            # 默认 40 超纲 + 40 在纲抽样
"""
import json
import os
import random
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
QF = os.path.join(HERE, "rag", "questions.jsonl")
URL = "http://127.0.0.1:8010/v1/ask"

rows = [json.loads(l) for l in open(QF, encoding="utf-8") if l.strip()]
ins = [r for r in rows if r["gold_pid"]]
ood = [r for r in rows if not r["gold_pid"]]
random.seed(7)
ins_sample = random.sample(ins, min(40, len(ins)))


def ask(q):
    body = json.dumps({"question": q}).encode("utf-8")
    req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    return d, time.time() - t0


def run(name, items, want_refusal):
    ok = 0
    lat = []
    for r in items:
        d, el = ask(r["question"])
        lat.append(el)
        if bool(d.get("refused")) == want_refusal:
            ok += 1
    print(f"{name}: {ok}/{len(items)}  平均 {sum(lat)/len(lat):.2f}s")
    return ok, len(items)


t_all = time.time()
run("超纲 拒答正确", ood, True)
run("在纲 正常作答", ins_sample, False)
print(f"总耗时 {time.time()-t_all:.0f}s")