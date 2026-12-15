"""最小调用示例：标准库即可，不装依赖。

用法：
    python examples/ask.py "爬行垫什么材质的好？"
    set RAG_BASE=https://xxx.trycloudflare.com  # 换成当前公网地址
"""
import json
import os
import sys
import urllib.request

BASE = os.environ.get("RAG_BASE", "http://127.0.0.1:8010").rstrip("/")
KEY = os.environ.get("RAG_KEY", "")   # 服务端设了 API_KEYS 才需要


def ask(question):
    req = urllib.request.Request(
        BASE + "/v1/ask",
        data=json.dumps({"question": question}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    if KEY:
        req.add_header("Authorization", "Bearer " + KEY)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "爬行垫什么材质的好？"
    data = ask(q)
    print("回答：", data["answer"])
    print("方式：", data["mode"], "｜耗时：", data["latency_s"], "s")
    for i, src in enumerate(data.get("sources", []), 1):
        print(f"[{i}] {src['pid']}  {src['text'][:80]}")