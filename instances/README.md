# 实例模板

一个实例 = 一份语料 + 一份配置，共用同一个 `app.py`。上线时只改 `INSTANCE` 环境变量，不用改代码。

## 步骤

1. 复制本目录：`cp -r instances/_template instances/wenlv`
2. 把资料整理成语料（md/txt 目录可直接转）：
   ```bash
   python build_corpus.py --src D:\资料\瑞丽文旅 --out instances/wenlv/corpus.jsonl
   ```
   没有测试集就先手动问 30–50 条，把「问题 / 正确 pid」写进 `questions.jsonl` 再跑 `python eval.py` 调阈值。
3. 改 `config.json`：标题、副标题、示例输入、拒答措辞、门控阈值。
4. 启动：`$env:INSTANCE="wenlv"` 后照常 `uvicorn app:app --port 8010`。
5. 验收：`/health` 里 `instance=wenlv`、`paragraphs` 等于新语料段数、`dense_status=ready`。

## 字段说明

| 字段 | 作用 | 不填时 |
| --- | --- | --- |
| `title` / `subtitle` | 页面标题与副标题，`/meta` 下发给前端 | 通用文案 |
| `corpus` | 语料 jsonl，每行 `{"pid","text"}` | `rag/corpus.jsonl` |
| `questions` | 回归测试集，每行 `{"question","gold_pid"}`，超纲题 `gold_pid` 留空 | `rag/questions.jsonl` |
| `vec` | 向量缓存（首次编码后自动生成，需提交进仓库） | `rag/doc_vec.f32` |
| `static` | 前端页面 | `static/index.html` |
| `top_k` | 检索返回条数 | 5 |
| `w_bm25` / `w_dense` | 融合权重，两者和取 1 | 0.45 / 0.55 |
| `bm25_th` / `dense_th` | 双条件拒答阈值，两个都低于阈值才拒答 | 20 / 0.55 |
| `cov_span` | 门控看的段落数：1 = 只看 top1 的覆盖率（整库语料）；>1 = 改成只看 top1…N 里最高的字面覆盖率，不再看 BM25/向量阈值，适合几十段的文档库 | 1 |
| `answer_max_new` / `llm_timeout` | 生成 token 预算与超时（秒）；思考型模型额度给小了会吐空串 | 192 / 120 |
| `refusal` | 拒答话术 | `未找到` |
| `samples` | 页面预填的示例输入 | 空 |
| `ask_sys` / `ner_sys` | 覆盖系统提示词（留空用默认） | 默认 |

## 注意

- 实例目录里的文件名优先于根目录，所以可以只覆盖一部分（比如只放 `corpus.jsonl`，前端仍用根目录的）。
- 不同实例的语料不同，向量缓存**必须**分开放在各自目录里，模型或段数一变缓存会自动失效重算。
- `_template` 里的语料是占位文本，别拿它当产品上线。

## 自带的两个实例

| 目录 | 语料 | 说明 |
| --- | --- | --- |
| `portfolio/` | `rag/corpus.jsonl`（8000 段 DuReader） | 默认实例，`INSTANCE` 不填就是它；向量缓存 `rag/doc_vec.f32` |
| `selfdoc/` | `corpus.jsonl`（70 段，三份仓库文档转的） | 示例二：文档问答。不配任何模型也能跑（纯 BM25 + 抽取式原句） |

`selfdoc` 的语料随时可重建（多份资料空格隔开一起传给 `--src`；同名文件会自动变成 `README-n` / `instances-README-n`）：

    python build_corpus.py --src README.md instances/README.md docs/上线执行清单.md --out instances/selfdoc/corpus.jsonl

两点坑：

- 根目录 `.env` 里的 `BM25_TH` / `DENSE_TH` / `EX_COV_TH` 是进程级环境变量，会盖过实例 `config.json` 的同名字段；想按实例调阈值，启动前先把这几个变量清空。
- 向量缓存读可以回退根目录旧文件，但写永远写实例目录（`instances/<name>/`），新实例不会盖掉默认实例的 31 MB 缓存。

## 同时对外：一条隧道挂多个实例

不用重启切 `INSTANCE`，`app.py` 支持同进程挂载：

    /                 默认实例（INSTANCE）
    /i/<name>/        额外实例，例如 /i/selfdoc/
    /i                列出当前挂了哪些实例（JSON）

`EXTRA_INSTANCES` 默认 `selfdoc`，逗号分隔可挂多个，设成空串关闭。每个挂载实例语料、阈值、文案、系统提示词、运行计数各自独立，累计计数写 `instances/<name>/stats_total.json`；挂载失败只打一行 warning，不影响主实例。
