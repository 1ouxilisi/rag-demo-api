# -*- coding: utf-8 -*-
"""量一下"答案里的数字有没有在引用段落里出现"。

不调 LLM、不改服务：直接打 /v1/ask，把答案里的数字和它自己给的 sources 文本对比。
用法：python eval_numbers.py [n]
"""
import json, random, re, sys, time, urllib.request, os

BASE = "http://127.0.0.1:8010"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 40

# 语料里的数字千分位、全角数字先归一，再比"是否在第一手材料里出现过"
NUM = re.compile(r"\d+(?:\.\d+)?")


def norm(s: str) -> str:
    trans = str.maketrans("０１２３４５６７８９", "0123456789")
    s = s.translate(trans)
    return s.replace(",", "").replace("，", "")


def ask(q: str) -> dict:
    body = json.dumps({"question": q}).encode()
    req = urllib.request.Request(BASE + "/v1/ask", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())


rows = [json.loads(l) for l in open("rag/questions.jsonl", encoding="utf-8") if l.strip()]
pool = [r for r in rows if r.get("gold_pid")]  # 只取该作答的
random.seed(7)
sample = random.sample(pool, min(N, len(pool)))

answered = 0
with_num = 0
bad = []
t0 = time.time()
for i, r in enumerate(sample, 1):
    try:
        d = ask(r["question"])
    except Exception as e:
        print("ERR", r["question"][:20], e)
        time.sleep(3)
        continue
    if d.get("refused") or not d.get("answer"):
        time.sleep(2.4)
        continue
    answered += 1
    ans = norm(d["answer"])
    src_text = norm(" ".join(s.get("text", "") for s in (d.get("sources") or [])))
    nums = [n for n in NUM.findall(ans) if len(n) >= 2 or "." in n]
    if nums:
        with_num += 1
        missing = [n for n in nums if n not in src_text]
        if missing:
            bad.append({"q": r["question"], "answer": d["answer"], "missing": missing[:4],
                        "mode": d.get("mode")})
    if i % 10 == 0:
        print("... %d/%d  answered=%d  带数字=%d  有对不上的=%d" % (i, len(sample), answered, with_num, len(bad)))
    time.sleep(2.4)

print("\n=== 汇总 ===")
print("样本 %d，作答 %d，答案含数字 %d，其中数字对不上引用 %d" % (
    len(sample), answered, with_num, len(bad)))
if with_num:
    print("含数字答案里出错率：%.1f%%" % (100.0 * len(bad) / with_num))
for b in bad[:12]:
    print("-", b["q"][:24], "| 缺:", b["missing"], "|", b["answer"][:60])
print("用时 %.0fs" % (time.time() - t0))