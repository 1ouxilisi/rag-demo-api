# deploy-api · 可部署的检索问答内核（多实例）

把 portfolio-real 的两个案例（中文实体抽取、带引用的知识库问答）做成一个**纯 Python 后端**：仓库里不带模型权重，生成和向量都走 OpenAI 兼容接口——可以指本机 Ollama，也可以指云端服务。

同一个 `app.py` 可以跑多个垂直产品：换 `instances/<name>/` 下的语料与配置就是另一个实例，代码不动。默认实例 `portfolio` 使用内置 `rag/` 语料。

## 在线演示

打开就能问。首屏四个示例里前三个语料里有答案，第四个是故意超纲，用来验证「拒答」不是摆设。

- **地址是临时的**：走 Cloudflare quick tunnel，每次重启隧道都会换子域名。本机执行 `start-stack.ps1` 会重新拉起服务与隧道，并把当前地址写进 `CURRENT_URL.txt`。
- **固定入口**：作品集首页的「在线试用」、英文页和两份 PDF（作品集 PDF 第 2 页、链接索引 PDF）都不印隧道直链，而是指向静态跳转页 `https://1ouxilisi.github.io/go/rag/`。跳转页里只有一句 meta refresh 和一个链接，由 `publish-url.ps1` 跟着 `CURRENT_URL.txt` 更新；首页卡片则从 `data-api` 属性读当前地址去打 `/stats`。隧道换了子域名，读者点这个入口仍然到最新地址。
- **本机跑**：`python -m uvicorn app:app --port 8010`，打开 `http://127.0.0.1:8010`。
- **当前档位**：`llm_status=ready`。8000 段语料 + bge-m3 向量 + 本机 `qwen-rag:8b`（Ollama）作答，单问 0.9–1.6 秒，**全程不依赖云 Key**。模型没起来或探活失败时自动回退抽取式（只返回语料原句），不会硬编一个答案。

## 案例与指标

- **实体抽取（CLUENER2020，10 类）**：Qwen2.5-1.5B-Instruct + LoRA（r=8，约 0.59% 可训练参数），3,000 条样本训练；120 条 dev 子集 F1 从 base 0.079 提升到 0.660（bootstrap 95% CI [0.596, 0.718]），JSON 合法率 86.7% → 100%。
- **知识库问答（DuReader-robust，8,000 段）**：BM25 字符 n-gram + bge-m3（1024 维）向量融合检索，两段式门控（BM25/向量初筛 + IDF 字面覆盖率补刀）拒答超纲，生成后做引用支撑校验。200 可答题 + 40 超纲题回归：top1 72.5%、top5 90.0%、超纲拒答 82.5%。
- 生成走 OpenAI 兼容 Chat Completions——本机 Ollama 的 `qwen-rag:8b`，仓库不带权重；换成远端服务只改 `.env` 三行。

> 口径：NER 结果为 120 条子集、单次训练/单次评测，属 demo 级，不是生产级；RAG 纯 BM25 降级档门控不可靠（超纲拦截弱），公开演示建议配齐远端 embedding 走混合检索，上线后用 `rag/questions.jsonl` 回归再调阈值。

## 与本地版的区别

| 项 | 本地版（`../service`） | 本目录（API 版） |
|---|---|---|
| 检索 | BM25 + bge-small 向量混合 | BM25 + bge-m3（1024 维）混合，可切远端 |
| 生成 | 本地 Qwen2.5-1.5B + LoRA | OpenAI 兼容接口（本机 Qwen3-8B / 远端均可） |
| 模型权重 | 3 GB 随机器 | 仓库不带；权重在 Ollama 模型库 |
| 后端内存 | 数 GB | Python 侧数百 MB，模型内存由 Ollama 管 |
| 保留能力 | — | 引用溯源、超纲拒答、引用支撑校验、JSON 兜底解析 |
| 领域扩展 | 改代码 | 只加一个 `instances/<name>/` 目录，代码不动 |

> 作品叙事相应调整为：**RAG 检索工程 + 引用/拒答/校验逻辑 + 可替换的 LLM/embedding 后端**。本地小模型训练与评测过程仍以文档、截图、评测报告形式放在作品集里。

## 多实例：一个内核跑多个产品

一个实例 = 一份语料 + 一份配置。语料、文案、示例、门控阈值、系统提示词都在 `instances/<name>/config.json` 里，`app.py` 不认识任何具体领域。

```powershell
# 1) 复制模板
Copy-Item -Recurse instances\_template instances\wenlv

# 2) 把 md/txt 资料转成语料
.venv\Scripts\python build_corpus.py --src D:\资料\瑞丽文旅 --out instances\wenlv\corpus.jsonl

# 3) 改 instances\wenlv\config.json（标题/副标题/示例/refusal/阈值）

# 4) 切换实例
$env:INSTANCE="wenlv"
.venv\Scripts\uvicorn app:app --host 127.0.0.1 --port 8010
```

- 实例目录里缺哪个文件就退回根目录：只放 `corpus.jsonl` 也能跑，前端还用根目录的 `static/index.html`。
- 前端启动时读 `/meta` 拿标题、副标题、示例输入，**换实例不用改前端代码**。
- 每个实例的向量缓存必须各存各的（`doc_vec.f32` 在实例目录内），模型名与段数变化会自动失效重算。写缓存**永远写实例目录**；只有读的时候，实例里没有、根目录 `rag/doc_vec.f32` 存在，才回退用根目录那份（兼容默认实例还没迁移的旧布局）。
- 字段说明见 `instances/README.md`。
- **仓库自带两个开箱实例**：`portfolio`（`INSTANCE` 不填就是它，8000 段）与 `selfdoc`（把 `README.md`、`instances/README.md`、`docs/上线执行清单.md` 三份仓库文档转成 70 段，问这个项目自己的事）。`--src` 可以一次给多份资料，同名文件自动加目录前缀消歧（`README.md` 与 `instances/README.md` → `README-n` / `instances-README-n`）：

```powershell
.venv\Scripts\python build_corpus.py --src README.md instances/README.md docs/上线执行清单.md --out instances\selfdoc\corpus.jsonl
$env:INSTANCE="selfdoc"
.venv\Scripts\uvicorn app:app --host 127.0.0.1 --port 8010
# 不配任何模型也能跑（纯 BM25 + 抽取式原句）：自测 14 可答 + 6 超纲 → top1 7 / top5 11 / 放行 9（实际作答 7）、超纲拦截 6/6
```

### 一条隧道跑多个知识库（同进程挂载）

切 `INSTANCE` 重启终究只能对外露出一个实例。要同时对外，`app.py` 会把额外实例挂在同一进程里：

```
/                默认实例（INSTANCE，线上是 portfolio）
/i/<name>/       额外实例，例如 /i/selfdoc/
/i               有哪些实例可切换（JSON，前端与站点都读它）
```

- 默认开启，`EXTRA_INSTANCES=selfdoc`；要挂多个就写逗号分隔，设成空串等于关闭（单测和离线脚本就这么用）。
- 每个挂载实例是把 `app.py` 再当模板加载一次，**语料、阈值、文案、系统提示词、运行计数各自独立**；额外实例的累计计数落 `instances/<name>/stats_total.json`，不跟默认实例混。
- 额外实例起不来只打一行 warning，主实例照常服务。
- 前端 `static/index.html` 的接口地址跟着页面路径走（`const BASE = location.pathname...`），所以同一份页面挂在 `/` 和 `/i/selfdoc/` 下都能用；页脚会自动出现「换一个知识库 → …」的入口。
- 线上实测（2026-12-18）：`/health` = portfolio 8000 段；`/i/selfdoc/health` = selfdoc 70 段、dense ready（`instances/selfdoc/doc_vec.f32` 287 KB 已落盘）；`/i` 列出两者。

- 注意 `.env` 里的 `BM25_TH` / `DENSE_TH` / `EX_COV_TH` 是进程级环境变量，优先级高于实例 `config.json` 的同名字段；本机 `.env` 是按 portfolio 标的。换实例想用实例自己的阈值，启动前先把这几个变量清空或直接改 env。

### 关于检索档位（实测）

在 200 可答题 + 40 超纲题的评测集上：

- **混合检索（BM25 + bge-m3 向量）**：top1 命中 145/200（72.5%）、top5 180/200（90.0%）。相比纯 BM25，top1 涨 15.5 个点、top5 涨 12.5 个点。向量用本机 Ollama 跑 `bge-m3`，8000 段编码约 5 分钟一次，结果缓存成 `rag/doc_vec.f32`（31 MB），之后启动直接读缓存。
- **纯 BM25 降级**（未配 embedding）：top1 命中 57%、top5 命中 77.5%。仅用于临时演示。

一个反直觉的实测结论：**向量相似度当不了拒答门控**。把 `DENSE_TH` 从 0.30 扫到 0.70，40 道超纲题最多只拦住 1 道——跨领域的短问题在语义空间里离语料依然很近。真正管用的是 IDF 字面覆盖率（`EX_COV_TH`），所以门控现在是两道：先 `max(BM25) < BM25_TH 且 max(dense) < DENSE_TH`，再对 top1 做覆盖率补刀。

## 三档回答模式（没有 Key 也能对外跑）

服务按“当前有什么”自动选档，不需要改代码或重启：

| 档位 | 触发条件 | 行为 | 实测（200 可答 + 40 超纲） |
|---|---|---|---|
| 生成式 | LLM 探活通过 | 检索 5 段 → 模型按资料作答 → 引用支撑校验 | 端到端：超纲拒答 33/40（82.5%），在纲作答 35/40（87.5%），单问 0.9–2.0 s |
| 抽取式 | 未配 LLM，或探活失败 | 返回最相关段落里最匹配的原句 + 引用 | 作答率 85.5%，答案永远是语料原句 |
| 拒答 | 门控触发 | 返回拒答话术 + 命中的段落供核对 | 占上面 82.5% 的大头，剩下靠模型自己说“未找到” |

几点实现说明：

- **LLM 探活**：启动时用 1 token 的请求试一次，失败即判定不可用并降级；之后每 `LLM_CHECK_SEC`（默认 600 秒）后台重探，**换好 Key 不用重启，自动切回生成式**。
- **熔断**：生成式请求失败会立刻标记不可用，后续请求不再白等 20 秒超时，直接走抽取式。
- **抽取式门控**用 IDF 加权字面覆盖率（常用字权重低、专名权重高），比纯字符重合更能区分“问的是语料里的事”和“问的根本不在语料里”；阈值 `EX_COV_TH` 可调。
- 前端会读 `/meta` 的 `llm` 字段：不可用时把“信息抽取”页置灰并自动切到问答页，页脚标注“回答方式 抽取式原文”。
- **空输出兜底**：思考型模型（Qwen3 系）在额度小时会把 token 全花在推理上、正文返回空串，看起来就像“答不出”。现在首次返回空会自动换 4 倍额度再问一次；生成额度与超时用 `answer_max_new`（默认 192）、`llm_timeout`（默认 120 秒）按实例调。

所以**公网部署不再被 Key 卡住**：先上线跑抽取式，Key 修好后自动升级为生成式。

### 不收 Key 的生成式：本机 Ollama

不想用云端 Key，就把生成放在本机 GPU 上跑，接口完全一样（OpenAI 兼容）：

```powershell
# 1) 用本地 GGUF 建一个带 ChatML 模板的模型（Qwen2.5/Qwen3 都是 ChatML）
ollama create qwen-rag:8b -f Modelfile      # Modelfile: FROM ...gguf + TEMPLATE + stop 标记
# 2) .env 里改三行
LLM_BASE=http://127.0.0.1:11434/v1
LLM_KEY=ollama-local                        # 本地不校验，随便填
LLM_MODEL=qwen-rag:8b
```

两个必须踩准的坑：

- **Qwen3 要关思考**：不关的话 `max_tokens=64` 全被 `thinking` 吃掉，`content` 返回空，解析失败会被判成“未找到”。在这类模型上给 system prompt 末尾加 `/no_think` 即可（`instances/*/config.json` 的 `ask_sys` 可覆盖）。更彻底的做法是下面这条。
- **冷启动比探活超时还长**：8B 首次加载约 40–60 秒，超过 20 秒探活阈值就会被判 `invalid` 并降级。`start-ollama.ps1` 会先把模型拉热（`keep_alive=-1` 常驻显存）再启动服务，`start-stack.ps1` 已自动调用。

**本机跑就加一行 `LLM_NATIVE=1`**：Ollama 的 `/v1` 兼容层不认 `think:false`，思考型模型会把 token 烧在推理上。同一句自测里，`/v1` 花 14 秒、`content` 还是空串；改走原生 `/api/chat` 并带 `think:false`，0.8 秒就出正文。开关打开后问答改走原生接口，公网实测：portfolio 49 s → 9 s、selfdoc 121 s → 17 s，而且不再出现“其实能答却回一句文档里没有”。

实测（RTX 5060 Laptop 8G / qwen3-8b / 4096 ctx）：单问 0.9–1.7 s，答案必须是语料原句或短语，引用仍要过支撑校验，所以它不会自由发挥。

## 目录结构

```
deploy-api/
├─ app.py               # FastAPI 服务：/health /meta /extract /ask /（+ /v1/* 别名）
├─ eval.py              # 评测集回归脚本：python eval.py
├─ build_corpus.py      # 资料整理成 corpus.jsonl：md/txt → 分段 → jsonl
├─ instances/
│  ├─ README.md         # 实例字段说明与建库步骤
│  ├─ _template/        # 模板：config.json + 占位语料
│  └─ portfolio/        # 默认实例：文案/示例/阈值（语料沿用下面的 rag/）
├─ static/index.html    # 演示单页（两个 Tab，文案由 /meta 下发）
├─ rag/
│  ├─ corpus.jsonl      # 8000 段公开评测语料（6.3 MB）
│  ├─ questions.jsonl     # 200 可答题 + 40 超纲题（回归用）
│  ├─ gate.json         # 原版阈值存档（运行阈值以实例配置/环境变量为准）
│  └─ doc_vec.f32       # 向量缓存：首次编码后自动生成（约 31 MB），建议一并提交
├─ requirements.txt
├─ Dockerfile           # 任意容器主机部署；PORT 可覆盖
├─ Procfile             # Heroku 系平台
├─ render.yaml          # Render Blueprint 一键部署
├─ start-stack.ps1      # Windows 本机幂等拉起：服务 + 公网隧道，并写出当前地址
├─ .github/workflows/ci.yml  # 推代码即跑：导入、/health、一次问答
├─ .env.example         # 环境变量样例（复制为 .env 或填到托管平台）
├─ LICENSE              # MIT
└─ .gitignore
```

## 本地运行

两种填法二选一：复制 `.env.example` 为 `.env` 后填值（`app.py` 启动时会读同目录 `.env`，已存在的同名环境变量优先），或在终端里用 `$env:` 设置。

```powershell
cd deploy-api
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 方式一（推荐）：复制 .env.example 为 .env，填好后直接启动
Copy-Item .env.example .env

# 方式二：临时用环境变量
$env:LLM_BASE="https://api.siliconflow.cn/v1"   # 或 https://api.deepseek.com/v1
$env:LLM_KEY="你的密钥"
$env:LLM_MODEL="Qwen/Qwen2.5-7B-Instruct"      # 按所选平台模型名填写

$env:EMB_BASE="https://api.siliconflow.cn/v1"
$env:EMB_KEY="你的密钥"
$env:EMB_MODEL="BAAI/bge-m3"                   # 硅基流动没有 bge-small 系列

.venv\Scripts\uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 http://127.0.0.1:8000 。`/health` 里：未配 LLM 时 `llm_configured: false`；未配 embedding 时 `dense_status: "off"`，走纯 BM25 降级档。

### 向量缓存（重要）

- 首次编码成功后会把向量写到 `rag/doc_vec.f32`（8000 × 1024，约 31 MB）。之后启动直接读该文件，**0.3 秒**就绪，不再调远端。
- 想省掉线上冷启动的 2–5 分钟编码：本地配齐 `EMB_*`、启动一次、确认生成了 `rag/doc_vec.f32`，然后把这个文件一起提交进仓库。
- 缓存里有模型名，换了 `EMB_MODEL` 会自动失效并重新编码，不会拿错的向量硬算。
- 向量预热默认在后台线程跑，端口先起来；`EMB_WARMUP=sync` 可改成启动时同步编码（评测更稳，但托管平台可能判部署超时）。

### 自愈：watchdog.ps1（本机长期挂着的场景）

服务是被人点开的链接，挂了没人知道，所以要有人盯着：

- `watchdog.ps1` 每 30 秒打一次 `/health`，连续两次失败就重启 uvicorn（只杀 8010 上的 python，8000 的 wslrelay 永远不碰）；探活要求返回 `"ok": true`，不是只要 TCP 通。
- 隧道那头：`cloudflared` 进程不在时，**后台**拉起 `retry-tunnel.ps1` 拿新地址（quick tunnel 被 Cloudflare 429 时约 5 分钟试一次、最多 24 次），拿到后由它调 `publish-url.ps1` 把新地址推回作品集站点并提交。重试在独立进程（`tunnel-retry.lock` 里记 pid，同时只跑一个）里等，健康检查照常每 30 秒一次，不会被隧道重试堵住。
- 公网探活（2026-12-18 加）：`cloudflared` 进程活着不等于隧道活着（边缘连接断了但进程还在，本地 `/health` 正常、访客却拿 502）。watchdog 每 10 轮（约 5 分钟）拿 `CURRENT_URL.txt` 里的地址打一次公网 `/health`；连续 3 次不通（>15 分钟）就杀掉 cloudflared，下一轮循环照常走「隧道没了 → retry-tunnel 后台重拿地址」。重试进行中（`tunnel-retry.lock` 在）时跳过公网探活，避免自己打自己。本轮首次探活成功会在日志记一行 `tunnel: public check ok (first of this run)`。
- 故障复盘（2026-12-17/18）：`publish-url.ps1` 带 `$ErrorActionPreference = 'Stop'`，`git pull` 报错时异常冒泡把 watchdog 整个带崩；`retry-tunnel.ps1` 又同步阻塞两小时，期间健康检查停摆，服务从 12-17 早上起没人拉起来，直到 12-18 下午人工发现。现在 watchdog 每一步都包 try/catch，`publish-url.ps1` 自身改为永远 exit 0（失败只打印一行），`retry-tunnel.ps1` 独立进程 + 锁文件。
- 推站点走两条路：先本地 git（`pull --ff-only` → 改 → commit → push 重试 4 次）；github.com:443 被 reset 时（2026-12-18 实测 `api.github.com` 仍通）自动退回 **GitHub contents API**：GET 远端文件 → 正则替换 → PUT 提交，token 从 Windows 凭据管理器（`git:https://github.com`）读取，不落盘。回退直接改远端内容，不会拿本地陈旧副本覆盖别人刚推的改动。
- 每次同步就改两个文件：`index.html`（链接的 `data-api` 属性）和 `go/rag/index.html`（固定跳转页里的三处地址）。其余页面（`portfolio-en.html`、`portfolio-links.html`）和 PDF 只认固定入口 `https://1ouxilisi.github.io/go/rag/`，不再写隧道地址，所以不会再见过期直链（2026-12-18 之前 PDF 和链接索引里印的是旧隧道地址，已取消）。
- git push 卡死的另一个坑（2026-12-18）：Windows 凭据管理器里 GitHub 存了**两个账号**（`1ouxilisi` 和 `x-access-token`），GCM 会弹窗让人选账号，非交互环境下就一直卡在 `git-credential-manager get`。删掉重复的 `git:https://x-access-token@github.com` 后恢复即时返回；判断方法：`GCM_TRACE=<文件>` 跑 `git credential fill`，日志里会写 `Multiple accounts available - prompting user to select one...`。
- 单实例靠命名互斥量，重复启动只会打印 `another instance is already running`；启动后有 180 秒宽限期，避免和 `start-stack.ps1` 抢着起服务。
- 开机自启：`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\rag-watchdog.cmd`（和 `rag-demo.cmd` 并存，一个拉起、一个看护）。
- 日志 `watchdog.log`（自动截断到最近 200 行）。实测：杀掉 uvicorn 后约 60–90 秒自动回到 `llm_status=ready`，隧道地址不变。
- 重启后会**自动预热**：服务刚起来时 Ollama 是冷的，第一个真实访客要等 20–30 秒；watchdog 在 health 通过后立刻发一个内部问题（题面用 `\u` 转义，保持脚本纯 ASCII），把权重重新拉回显存，日志记 `warmup: first answer in Ns`。实测 19:53:33 恢复、19:53:34 预热完成（2 秒，模型仍在显存时）。

## 部署

三条路，按「有没有卡/域名」选：

| 方式 | 需要什么 | 地址稳定性 |
|---|---|---|
| `start-stack.ps1` + Cloudflare quick tunnel | 无 | 临时，重启隧道换子域名 |
| Render Blueprint（`render.yaml`） | 建服务前需**绑卡验证**（$1 预授权，不扣费） | 固定 |
| 任意 Docker 主机（`Dockerfile`） | 一台能跑容器的机器 | 取决于机器 |

```bash
docker build -t rag-demo-api .
docker run -p 8010:8010 -e PORT=8010 rag-demo-api
```

### Render 步骤

> 注册、绑卡、绑仓库、填密钥等操作由本人在平台完成；以下为步骤清单。

1. 把 `deploy-api` 目录推到一个 GitHub 仓库（**不要把密钥写进代码或 `.env` 提交**）。
2. Render → New → Web Service → 连接该仓库。
3. 配置：
   - Language：Python 3
   - Build Command：`pip install -r requirements.txt`
   - Start Command：`uvicorn app:app --host 0.0.0.0 --port $PORT`
4. Environment Variables 填写：
   - `LLM_BASE`、`LLM_KEY`、`LLM_MODEL`
   - `EMB_BASE`、`EMB_KEY`、`EMB_MODEL`（推荐配齐，启用混合检索与向量门控；`EMB_MODEL` 填 `BAAI/bge-m3`）
   - 可选 `INSTANCE`（默认 `portfolio`，换实例才需要填）
   - 可选 `BM25_TH`（默认 20）、`DENSE_TH`（默认 0.55）、`EMB_WARMUP`（默认 bg）
   - 可选 `EMB_QUERY_TIMEOUT`（默认 5 秒）：单条查询的 embedding 超时就这一次退回纯 BM25，避免机器被别的任务占满时整个请求跟着卡住
   - 可选 `API_KEYS`（开对外 API 时填，逗号分隔多把）、`RATE_PER_MIN`（默认 30）、`CORS_ORIGINS`（默认 `*`）
   - 可选 `STATS_FILE`（累计运行计数的落盘路径，默认项目根目录 `stats_total.json`；不设也自动用这个默认值）
   - 若已提交 `rag/doc_vec.f32`，冷启动直接读缓存，不产生编码费用
5. 部署完成后访问给的公网 URL；免费档 15 分钟无流量会休眠，下次请求冷启动约 1 分钟。

备选：Koyeb、Railway 试用额度；启动命令同理。512 MB 免费档实测余量足够：倒排索引工作集约 **147 MB**，1024 维向量 float32 存储约 **32 MB**，整体不足 200 MB。若托管平台提示超限，先不配 `EMB_*` 或改用 `netease-youdao/bce-embedding-base_v1`（768 维）。

## 接口

| 方法 | 路径 | 入参 | 返回 |
|---|---|---|---|
| GET | `/health` | — | `{ok, instance, title, paragraphs, llm_configured, llm_ready, llm_status, llm_error, answer_mode, dense_*, top_k, bm25_th, dense_th, ex_cov_th, auth_required, rate_per_min}` |
| GET | `/meta` | — | `{instance, title, subtitle, hero, examples, metrics, links, samples, refusal, paragraphs, llm}`（前端文案与首屏全部来源） |
| POST | `/extract` | `{"text": "..."}` | `{entities, raw, mode, latency_s}` |
| POST | `/ask` | `{"question": "..."}` | `{answer, citations, refused, mode, sources, latency_s}` |
| GET | `/stats` | — | `{uptime_s, asks, answered, refused, refusal_rate, by_mode, extract_calls, avg_latency_s, max_latency_s, since, session}`（顶层为跨重启累计；`session` 为本次进程） |

> `/ask` 的 `mode` 取 `llm` / `extractive` / `gate`，前端据此显示“生成式回答 / 抽取式原文 / 拒答”。

> `/v1/extract`、`/v1/ask` 与上面两个路径等价，方便当正式 API 调；`/docs` 有自动生成的交互文档。
> 设置 `API_KEYS` 后，POST 接口需带 `X-API-Key: <key>` 或 `Authorization: Bearer <key>`，否则 401；每 IP 每分钟超过 `RATE_PER_MIN`（默认 30）返回 429。
> 模型未配置或远端调用失败时，两个推理接口返回 HTTP 200 + 兜底空结构，并带 `error` 简短提示，不抛出内部堆栈。入参非空且有长度上限（抽取 2000 字、提问 500 字），非法入参由 FastAPI 返回 422。

**别人怎么调**：`examples/ask.py`（纯标准库）和 `examples/ask.mjs`（Node 18+ 自带 fetch，零依赖），改 `RAG_BASE` 指到当前地址即可，设了 `API_KEYS` 再加 `RAG_KEY`。

```bash
curl -s -X POST "$RAG_BASE/v1/ask" -H "Content-Type: application/json" \
  -d '{"question":"爬行垫什么材质的好？"}'
```

想看服务被用了多少次：`curl -s "$RAG_BASE/stats"`，`by_mode` 直接给出生成式/抽取式/拒答各多少条。该接口只读、不含任何问题内容。顶层字段是**累计计数**：每次计数变化都原子写到 `stats_total.json`（`STATS_FILE` 可改路径），重启后接着累，`since` 记第一次落盘时间，`session` 是本次进程的计数——所以 watchdog 重启、每天开机不会把作品集上的「已答 N 问」清零（2026-12-18 加）。文件缺失或写坏时按从零开始处理，落盘失败不影响问答。看护脚本的预热请求带 `X-Warmup: 1`，不计入，所以 `asks` 是真实访客数。

**手机端验收**：`python tools/mobile_check.py <url>` 用无头 Edge + CDP 把视口真设成 390×844（不是把桌面页截窄），等 `/meta` 文案到位后量 `scrollWidth` 与逐个元素的越界情况，并出全页截图 `docs/mobile-390.png`。退出码 0 才算过。

## 阈值与评测

- 门控（配齐 embedding 时）：`BM25_TH`（BM25 最高分）与 `DENSE_TH`（向量最大相似度）**同时低于**阈值才判为语料未覆盖、直接拒答。阈值原是在混合检索下标定的；上线后建议用 `rag/questions.jsonl`（200 可答题 + 40 超纲题）回归一遍，必要时调整。`rag/gate.json` 仅为原版存档，运行时不读取。
- 纯 BM25 降级档没有向量信号，门控不可靠，不要据此评估拒答能力。
- 本地/上线后跑回归：在 `deploy-api` 目录执行 `python eval.py`，查看 top1/top5 命中与超纲拦截。
- 端到端回归：`eval_live.py` 直接打已部署的 `/ask`，把“有没有答、引对没引对、超纲挡没挡、延迟多少”一起统计（`--base`、`--q` 可指定实例与题库，打公网同样可用）。2026-12-18 对 selfdoc（77 段文档）实测：**在纲作答 11/14、引用命中 8/14、超纲拦截 6/6，延迟中位 17.2s、最大 32.4s**；三道漏答都停在门控（措辞差得远，检索信号本身弱），不是生成侧乱拒。
- 引用校验：答案必须能在段落中找到原句、或数字全部命中、或最长公共片段 ≥ 8 字符；不满足的引用会被剔除，避免把无关段落挂上来。命令/参数这类几乎不可能逐字照抄的答案，另有一条宽松通道（数字必须全对上 + 答案用词在段落里的 IDF 覆盖 ≥ 0.85）；两条都不给，就从模型指的那段摘一句原文改走抽取式，而不是直接甩“文档里没有”。
- 分词带标识符：中文按字 + 二元组切，同时把 `/stats`、`EMB_WARMUP`、`$RAG_BASE/stats` 这类串整串留一份（再按 `/ .` 拆开），否则问“/stats 返回什么”这种题会被拆成单字母、命中不了。改完 portfolio 纯 BM25 档 top1 114→115、top5 155→158。
- 数字核查：`eval_numbers.py` 直接打 `/v1/ask`，把答案里的数字和它自己给的引用段落逐条比对。2026-12-15 抽 40 题（seed 7）：35 题作答、12 题答案含数字，**全部能在引用段落里找到，0 例外**。样本不大，但这个脚本可以随时重跑，不靠人记。
- CI 不只冒烟：`.github/workflows/ci.yml` 的 `retrieval` job 用纯 BM25 档跑 240 题，`EVAL_ASSERT=1` + `MIN_TOP1=114 / MIN_TOP5=155`，掉到基线以下直接红。BM25 是确定性的，所以这两个数是硬阈值，不是估计。
- 单测锁产品特征：`python -m unittest discover -s tests -v`，32 条、约 9 秒、不联网。覆盖分词、BM25 top1 锚点、门控该拒/该答（含阈值翻转）、IDF 覆盖率、引用支撑判定、JSON 兜底解析、`/stats` 计数与跨重启落盘/坏文件回退、`/meta` 与 `/health` 字段、多实例切换与配置/路径回退、向量缓存读写隔离、同进程多实例挂载与开关。改检索或门控先跑这个，再跑 `eval.py` 看整体指标。
- 算力被抢占时的表现：8B 和 bge-m3 都跑在本机 GPU 上，别的任务把显存/算力占满时，生成会超时并熔断到抽取式；查询 embedding 另有 `EMB_QUERY_TIMEOUT`（默认 5 秒），超时这一次退回纯 BM25。2026-12-15 实测：同机另一会话把 GPU 打到 95% 时，请求从 60 秒超时降到 1–5 秒内返回，代价是答案降级为语料原句。

## 安全与合规

- API 密钥只放平台环境变量，不进仓库；`.gitignore` 已排除 `.env`、`config.json`、`__pycache__`。
- 语料来自 DuReader-robust 公开评测集，仅保留演示所需片段，不再二次分发原始数据包。
- 演示数据为合成/公开评测内容，不含真实客户信息。
