# rag-demo-api · 可部署的检索问答内核（多实例）

纯 Python FastAPI 后端：每个实例 = 一份语料 + 一份配置，换 `instances/<name>/` 就是另一个领域，代码不动；仓库不带模型权重，生成与 embedding 走 OpenAI 兼容接口（本机 Ollama 或远端均可）。

**在线演示** → https://1ouxilisi.github.io/go/rag/ （固定入口；后端在本机 + Cloudflare quick tunnel，可能离线）。首屏四个示例里前三个有答案，第四个故意超纲。

---

## 数字

- **检索（DuReader-robust，8000 段，200 可答 + 40 超纲）**：BM25 + `bge-m3` 混合检索 top1 **72.5%**（145/200）、top5 **90.0%**（180/200）；纯 BM25 降级 top1 57%、top5 77.5%。
- **拒答与生成**：两段式门控超纲拒答 **33/40 (82.5%)**；生成式在纲作答 **35/40 (87.5%)**；单问 0.9–2.0 秒。
- **门控实测**：向量相似度单独当拒答门控不可靠——`DENSE_TH` 0.30→0.70，40 道超纲最多只拦 1 道；真正有效的是 `max(BM25)` + `max(dense)` 初筛后再用 IDF 字面覆盖率补刀。
- **测试**：32 个单测（约 9 秒、不联网）；CI 用纯 BM25 档跑 240 题，`MIN_TOP1=114 / MIN_TOP5=155` 硬门禁。

---

## 回答方式（自动选档，不用改代码）

| 档位 | 触发 | 行为 |
|---|---|---|
| 生成式 | LLM 探活通过 | 检索 5 段 → 模型按资料作答 → 引用支撑校验 |
| 抽取式 | 未配 LLM 或探活失败 | 返回最相关段落原句 + 引用；不会硬编答案 |
| 拒答 | 门控触发 | 返回拒答话术 + 命中段落供核对 |

LLM 探活失败会熔断到抽取式，并按 `LLM_CHECK_SEC` 后台重探；`/stats` 顶层计数落 `stats_total.json`，重启不清零。

---

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env        # 填 LLM_BASE / LLM_KEY / LLM_MODEL；EMB_* 可选
uvicorn app:app --host 127.0.0.1 --port 8010
# 打开 http://127.0.0.1:8010

# 无 Key 的本地 Ollama：
# LLM_BASE=http://127.0.0.1:11434/v1  LLM_KEY=ollama-local  LLM_MODEL=qwen-rag:8b
# 思考型 Qwen3 可设 LLM_NATIVE=1 走原生 /api/chat + think:false
```

API：`POST /ask` (`{"question": "..."}` → `answer/citations/refused/mode/sources/latency_s`)、`GET /health`、`GET /meta`、`GET /stats`、`POST /extract`；`API_KEYS` 可选，入参有长度上限（提问 500 字），非法入参 422。调用示例：`examples/ask.py`、`examples/ask.mjs`。

部署：`Dockerfile` 可跑任意容器主机；`render.yaml` 是 Render Blueprint（建服务前需绑卡验证）；本机 `start-stack.ps1` + Cloudflare quick tunnel 是临时地址，由站点 `/go/rag/` 跳转页跟随。

---

## 多实例

模板在 `instances/_template/`，复制成 `instances/<name>/`，放入 `corpus.jsonl` 并改 `config.json`（标题/示例/阈值/system prompt）。仓库自带两个开箱实例：`portfolio`（8000 段）与 `selfdoc`（把仓库文档转成 70 段自测）；同进程挂载用 `/i/<name>/`，开关 `EXTRA_INSTANCES`。字段说明见 [`instances/README.md`](instances/README.md)。

---

## 边界

- 这是 demo 级项目：RAG 语料来自 DuReader-robust 公开评测集，不含真实客户信息；200 题回归是自建评测，不是生产流量验证。
- 纯 BM25 降级档没有向量信号，门控不可靠，不要据此评估拒答能力；上线建议配齐 embedding 并用 `rag/questions.jsonl` 回归调阈值。
- 旧版 NER 结果（CLUENER2020 120 条 dev 子集，F1 0.079 → 0.660）是单次训练/单次评测，仅作案例记录，不是生产级。
- 演示后端在本机，可能离线；Cloudflare quick tunnel 重启会换子域名，固定入口 `/go/rag/` 会自动跟随。

MIT © 2026 Hongxin Zhang。
