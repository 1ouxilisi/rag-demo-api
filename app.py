# -*- coding: utf-8 -*-
"""
轻量 API 版 · 可部署的检索问答内核（多实例）

同一个 app.py 跑多个垂直产品：换 instances/<name>/ 下的语料与 config.json 就是另一个实例。
默认实例 portfolio 使用内置 rag/ 语料，行为与单实例版一致。

- 检索：选配远端 embedding 的 BM25 + 向量混合检索；未配回退纯 BM25
- 生成：远端 OpenAI 兼容 Chat Completions（LLM_BASE / LLM_KEY / LLM_MODEL）
- 保留能力：引用溯源、超纲拒答、引用支撑校验
- 对外服务：可选 API Key 鉴权、CORS、每 IP 限流

环境变量：
  INSTANCE    实例名，默认 portfolio（对应 instances/<name>/config.json）
  EXTRA_INSTANCES 额外挂载的实例，逗号分隔，默认 selfdoc（挂在 /i/<name>/）；设空串关闭
  LLM_BASE    例 https://api.siliconflow.cn/v1
  LLM_KEY     API Key（不要提交进仓库）
  LLM_MODEL   例 Qwen/Qwen2.5-7B-Instruct
  EMB_BASE    可选，远端 embedding 基座，例 https://api.siliconflow.cn/v1
  EMB_KEY     可选，embedding API Key
  EMB_MODEL   可选，例 BAAI/bge-m3（硅基流动没有 bge-small 系列）
  BM25_TH     覆盖实例配置的拒答门控 BM25 阈值
  DENSE_TH    覆盖实例配置的向量相似度阈值
  API_KEYS    逗号分隔；设置后 POST 接口需带 X-API-Key 或 Authorization: Bearer
  RATE_PER_MIN 每 IP 每分钟请求上限，默认 30，设 0 关闭
  CORS_ORIGINS 逗号分隔的允许来源，默认 *
  STATS_FILE  累计运行计数落盘路径，默认项目根目录 stats_total.json
  EMB_WARMUP  sync|bg，向量预热方式，默认 bg（后台编码，端口先起来）
  PORT        默认 8000
"""
import array
import importlib.util
import json
import math
import os
import re
import struct
import sys
import threading
import time
import difflib
import urllib.request

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

BASE = os.path.dirname(os.path.abspath(__file__))


def _load_env_file(path):
    """极简 .env 读取：KEY=VALUE 逐行，已存在的环境变量优先，不引入额外依赖。
    形如 pk-xxxxxxxx 的占位符视为未填写，避免拿假 Key 去请求换回 401 噪声。"""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if not k or re.search(r"x{8,}", v, re.I):
                continue
            if k not in os.environ:
                os.environ[k] = v


_load_env_file(os.path.join(BASE, ".env"))

# ---------------- 实例配置 ----------------
# 一个实例 = 一份语料 + 一套文案/阈值/提示词。实例目录缺哪个文件就退回项目根目录，
# 所以没建实例目录时行为和原来的单实例版完全一致。
INSTANCE = (os.environ.get("INSTANCE") or "portfolio").strip()
INST_DIR = os.path.join(BASE, "instances", INSTANCE)

# 同进程里额外挂载的实例（见文件末尾）：[{"name","title","paragraphs","path"}]
_MOUNTED = []


def _ask_sys(refusal):
    return (
        "你是检索问答助手。只能依据【资料】回答，答案必须是资料中的原句或短语。"
        "答案控制在一两句话以内，不要贴多行命令或代码块。"
        f"用 citations 给出依据的资料编号；资料里没有答案就写“{refusal}”。"
        '只输出 JSON：{"answer": "...", "citations": [1]}'
    )


DEFAULT_CFG = {
    "title": "Retrieval demo · RAG + extraction",
    "subtitle": "BM25 + 向量混合检索 · 引用溯源 · 超纲拒答 ｜ 生成走 OpenAI 兼容远端模型 ｜ 纯 Python 后端，不携带模型权重",
    "corpus": "rag/corpus.jsonl",
    "questions": "rag/questions.jsonl",
    "vec": "rag/doc_vec.f32",
    "static": "static/index.html",
    "top_k": 5,
    "w_bm25": 0.45,
    "w_dense": 0.55,
    "bm25_th": 20.0,
    "dense_th": 0.55,
    "refusal": "未找到",
    "samples": {},
    # 首屏用：一句定位、可点示例、指标条、页脚链接；缺省就不渲染
    "hero": "",
    "examples": [],
    "metrics": [],
    "links": [],
    "ask_sys": "",
    "ner_sys": "",
    # 生成侧两个可调项：思考型模型会把 token 花在推理上，额度小就直接吐空串
    "answer_max_new": 192,
    "llm_timeout": 120,
}

NER_SYS = (
    "你是信息抽取引擎。从用户给出的中文文本中抽取实体，只输出 JSON。"
    "键必须是这些英文类别之一：name, position, company, government, organization, address, scene, movie, book, game；"
    "值是文本中出现的实体原样字符串组成的数组；某一类没有实体就不要输出该键。"
)


def _load_cfg():
    cfg = dict(DEFAULT_CFG)
    p = os.path.join(INST_DIR, "config.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig") as f:
            cfg.update(json.load(f))
    if not cfg.get("ask_sys"):
        cfg["ask_sys"] = _ask_sys(cfg.get("refusal") or "未找到")
    if not cfg.get("ner_sys"):
        cfg["ner_sys"] = NER_SYS
    return cfg


CFG = _load_cfg()
REFUSAL = str(CFG.get("refusal") or "未找到")


def _path(rel):
    """实例目录内有同名文件就用实例的，否则退回项目根目录。"""
    if not rel:
        return ""
    if os.path.isabs(rel):
        return rel
    p = os.path.join(INST_DIR, rel)
    return p if os.path.exists(p) else os.path.join(BASE, rel)


def _num(name, default, cast=float):
    v = os.environ.get(name, "").strip()
    try:
        return cast(v) if v else cast(default)
    except ValueError:
        return cast(default)


LLM_BASE = os.environ.get("LLM_BASE", "").rstrip("/")
LLM_KEY = os.environ.get("LLM_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")


def _native_chat_url():
    """本机 Ollama 的原生接口地址：把 /v1 兼容前缀去掉再拼 /api/chat。"""
    b = (LLM_BASE or "").rstrip("/")
    if b.endswith("/v1"):
        b = b[:-3]
    return b + "/api/chat"
BM25_TH = _num("BM25_TH", CFG["bm25_th"])

# 可选：远端 OpenAI 兼容 embedding（/embeddings）。配齐后走 BM25 + 向量混合检索，
# 并用向量相似度做超纲门控；未配齐则降级为纯 BM25（检索排序与拒答能力相应下降）。
EMB_BASE = os.environ.get("EMB_BASE", "").rstrip("/")
EMB_KEY = os.environ.get("EMB_KEY", "")
EMB_MODEL = os.environ.get("EMB_MODEL", "")
DENSE_TH = _num("DENSE_TH", CFG["dense_th"])
EMB_BATCH = 64

# 抽取式兜底单独的门控：最佳原句与问题的 IDF 加权覆盖率低于该值就拒答。
# 0.33 是在 200 可答 + 40 超纲上标定的（在纲放行约 85%，超纲拦截约 82%）；
# 配齐 LLM 后走双条件门控，这个阈值只在降级档生效。
EX_COV_TH = _num("EX_COV_TH", CFG.get("ex_cov_th", 0.33))
# 单条查询 embedding 的超时（秒）；超时就这一次退回纯 BM25，不让请求卡住。
EMB_QUERY_TIMEOUT = _num("EMB_QUERY_TIMEOUT", 5, float)

TOP_K = int(CFG.get("top_k", 5))
W_BM25 = float(CFG.get("w_bm25", 0.45))
W_DENSE = float(CFG.get("w_dense", 0.55))

# 对外服务：鉴权 / 限流 / 跨域
API_KEYS = {k.strip() for k in os.environ.get("API_KEYS", "").split(",") if k.strip()}
RATE_PER_MIN = int(_num("RATE_PER_MIN", 30, int))
CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()] or ["*"]

app = FastAPI(title=str(CFG["title"]), description=str(CFG["subtitle"]), version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

_HITS = {}          # ip -> 最近一分钟的时间戳列表
_HITS_LOCK = threading.Lock()


def _client_ip(req):
    fwd = req.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return req.client.host if req.client else "unknown"


def _guard(req):
    """鉴权（可选）+ 每 IP 每分钟限流，保护免费额度和 API 账单。"""
    if API_KEYS:
        tok = req.headers.get("x-api-key", "").strip()
        if not tok:
            auth = req.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                tok = auth[7:].strip()
        if tok not in API_KEYS:
            raise HTTPException(status_code=401, detail="需要有效的 API Key")
    if RATE_PER_MIN > 0:
        ip = _client_ip(req)
        now = time.time()
        with _HITS_LOCK:
            if len(_HITS) > 4096:      # 简单清理，避免长期运行无限增长
                for k in [k for k, v in _HITS.items() if not v or now - v[-1] > 60]:
                    _HITS.pop(k, None)
            q = [t for t in _HITS.get(ip, []) if now - t < 60]
            if len(q) >= RATE_PER_MIN:
                raise HTTPException(status_code=429, detail=f"请求过于频繁，每分钟上限 {RATE_PER_MIN} 次")
            q.append(now)
            _HITS[ip] = q


# ---------------- 语料与 BM25 索引 ----------------
CORPUS_PATH = _path(CFG["corpus"])
CHUNKS = [json.loads(l) for l in open(CORPUS_PATH, encoding="utf-8") if l.strip()]
N = len(CHUNKS)


def grams(t):
    t = re.sub(r"\s+", "", t or "")
    g = list(t) + [t[i:i + 2] for i in range(len(t) - 1)]
    # 技术文档里 /stats、EMB_WARMUP、API_KEYS 这类标识符被拆成单字就没了区分度，
    # 整串留一份（原样 + 小写），问「/stats 返回什么」才命得中。
    for w in re.findall(r"[A-Za-z0-9_./-]{2,}", t):
        g.append(w)
        g.append(w.lower())
        # $RAG_BASE/stats、instances/selfdoc 这类带路径的串再按 / 和 . 拆开，
        # 问「/stats 返回什么」时才能和正文里的 $RAG_BASE/stats 对上。
        for part in re.split(r"[./]+", w):
            if len(part) >= 2:
                g.append(part)
                g.append(part.lower())
    return g


# 倒排索引：gram -> array('I')，每条把 (doc_id << 8 | tf) 打进一个整数。
# 相比给每篇文档存一份 gram 列表（实测 351 MB），这套约 100 MB，且查询只碰命中的 gram。
# tf 用 8 位存，超过 255 的按 255 截断（BM25 在该区间早已饱和）。
POST = {}
DLEN = [0] * N
for _i, _c in enumerate(CHUNKS):
    _g = grams(_c["text"])
    DLEN[_i] = len(_g)
    _cnt = {}
    for _w in _g:
        _cnt[_w] = _cnt.get(_w, 0) + 1
    for _w, _f in _cnt.items():
        POST.setdefault(_w, array.array("I")).append((_i << 8) | min(_f, 255))

DF = {w: len(a) for w, a in POST.items()}
AVG = sum(DLEN) / N


def _post_json(url, payload, key, timeout=60):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _l2(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _embed_batch(texts, timeout=60):
    data = _post_json(
        EMB_BASE + "/embeddings",
        {"model": EMB_MODEL, "input": texts},
        EMB_KEY,
        timeout=timeout,
    )
    return [array.array("f", _l2(d["embedding"])) for d in data["data"]]


def embed_texts(texts, timeout=60):
    """批量调远端 embedding，返回 L2 归一化后的 float32 数组。
    用 array('f') 而不是 list[float]：1024 维 × 8000 段从约 260MB 降到约 32MB。"""
    out = []
    for i in range(0, len(texts), EMB_BATCH):
        out.extend(_embed_batch(texts[i:i + EMB_BATCH], timeout=timeout))
    return out


DENSE_OK = bool(EMB_BASE and EMB_KEY and EMB_MODEL)

# ---------------- 生成模型可用性自检 ----------------
# 配了 key 不等于 key 能用（写成错的、额度用完、模型下线都会静默失败）。
# 启动时探一次，失败就降级为抽取式；之后每隔 LLM_CHECK_SEC 秒后台重探，
# 换好 key 不用重启服务，自动切回生成式。
LLM_CHECK_SEC = int(_num("LLM_CHECK_SEC", 600, int))
_LLM_OK = None          # None=未检测 / True=可用 / False=不可用
_LLM_ERR = ""
_LLM_CHECKED = 0.0


def llm_configured():
    return bool(LLM_BASE and LLM_KEY and LLM_MODEL)


def _probe_llm():
    global _LLM_OK, _LLM_ERR, _LLM_CHECKED
    if not llm_configured():
        _LLM_OK, _LLM_ERR, _LLM_CHECKED = False, "未配置", time.time()
        return False
    try:
        if _num("LLM_NATIVE", 0) > 0:
            # 本机模型冷启动要几十秒（显存被别的东西占着时更久），用 /v1 小超时探活会把
            # “正在加载”误判成“不可用”，然后整段时间所有提问都被降级成拒答。
            # 走和生成同一条原生通道，超时给足，顺带把模型顶进显存常驻。
            _post_json(_native_chat_url(),
                       {"model": LLM_MODEL, "messages": [{"role": "user", "content": "ping"}],
                        "stream": False, "think": False,
                        "keep_alive": int(CFG.get("llm_keep_alive", -1)),
                        "options": {"temperature": 0.0, "num_predict": 1}},
                       LLM_KEY, timeout=float(CFG.get("llm_probe_timeout", 90)))
            _LLM_OK, _LLM_ERR = True, ""
        else:
            data = _post_json(
                LLM_BASE + "/chat/completions",
                {"model": LLM_MODEL, "messages": [{"role": "user", "content": "ping"}],
                 "max_tokens": 1, "temperature": 0.0, "stream": False},
                LLM_KEY, timeout=20,
            )
            _LLM_OK = bool(data.get("choices"))
            _LLM_ERR = "" if _LLM_OK else "返回结构异常"
    except Exception as exc:
        _LLM_OK = False
        _LLM_ERR = str(exc)[:160]
    _LLM_CHECKED = time.time()
    print(f"llm probe: ok={_LLM_OK} err={_LLM_ERR}", flush=True)
    return _LLM_OK


def llm_ready():
    """供请求路径判断：已知不可用就别再花一次 20 秒超时。"""
    if not llm_configured():
        return False
    if _LLM_OK is False and time.time() - _LLM_CHECKED > LLM_CHECK_SEC:
        threading.Thread(target=_probe_llm, daemon=True).start()   # 到期后台重探
    return _LLM_OK is not False


def llm_status():
    if not llm_configured():
        return "off"
    if _LLM_OK is None:
        return "checking"
    return "ready" if _LLM_OK else "invalid"


threading.Thread(target=_probe_llm, daemon=True).start()
DOC_VEC = None                 # 预热完成后由后台线程写入，此后只读
VEC_DIM = 0
_VEC_READY = threading.Event()
_VEC_ERROR = ""
_SUMPROD = hasattr(math, "sumprod")   # Python 3.12+ 的 C 实现点积，比生成器快数倍

# 向量缓存：首次编码后落盘（约 32 MB），之后冷启动直接读文件，省掉 2–5 分钟远端编码。
# 缓存属于实例（不同实例语料不同，不能混用）。读可以回退到根目录的旧缓存（兼容默认实例
# 还没迁移的情况），但**写永远写进实例目录**——否则新实例首次编码会盖掉根目录里
# 默认实例那份 31 MB 的 rag/doc_vec.f32。
def _vec_targets(rel, inst_dir, base):
    """返回 (读路径, 写路径)。VEC_FILE 环境变量可整体覆盖（托管平台/测试用）。"""
    rel = rel or "doc_vec.f32"
    if os.path.isabs(rel):
        return rel, rel
    inst = os.path.normpath(os.path.join(inst_dir, rel))
    root = os.path.normpath(os.path.join(base, rel))
    if os.path.exists(inst) or root == inst or not os.path.exists(root):
        return inst, inst
    return root, inst


if os.environ.get("VEC_FILE"):
    VEC_FILE = VEC_SAVE_FILE = os.environ["VEC_FILE"]
else:
    VEC_FILE, VEC_SAVE_FILE = _vec_targets(CFG["vec"], INST_DIR, BASE)


def _save_vec(vecs, dim):
    try:
        d = os.path.dirname(os.path.abspath(VEC_SAVE_FILE))
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = VEC_SAVE_FILE + ".tmp"
        with open(tmp, "wb") as f:
            m = EMB_MODEL.encode("utf-8")
            f.write(struct.pack("<IIH", len(vecs), dim, len(m)))
            f.write(m)
            for a in vecs:
                f.write(a.tobytes())
        os.replace(tmp, VEC_SAVE_FILE)
        print(f"向量缓存已写入 {VEC_SAVE_FILE}", flush=True)
    except Exception as exc:  # 只读文件系统等：缓存失败不影响服务
        print(f"[warn] 向量缓存写入失败：{exc}", flush=True)


def _load_vec():
    with open(VEC_FILE, "rb") as f:
        n, dim, mlen = struct.unpack("<IIH", f.read(10))
        model = f.read(mlen).decode("utf-8")
        buf = f.read()
    if n != N:
        raise ValueError(f"缓存条数 {n} 与语料 {N} 不一致")
    if model != EMB_MODEL:
        raise ValueError(f"缓存模型 {model} 与当前 {EMB_MODEL} 不一致")
    if len(buf) != n * dim * 4:
        raise ValueError("缓存文件长度不符")
    stride = dim * 4
    out = []
    for i in range(n):
        a = array.array("f")
        a.frombytes(buf[i * stride:(i + 1) * stride])
        out.append(a)
    return out, dim


def _warmup():
    global DOC_VEC, VEC_DIM, _VEC_ERROR
    try:
        if os.path.exists(VEC_FILE):
            t0 = time.time()
            print("loading cached vectors ...", flush=True)
            vecs, dim = _load_vec()
            DOC_VEC, VEC_DIM = vecs, dim
            _VEC_READY.set()
            print(f"vectors from cache: {len(vecs)} x {dim} in {time.time() - t0:.1f}s", flush=True)
            return
    except Exception as exc:
        print(f"[warn] 向量缓存不可用，改为远端编码：{exc}", flush=True)

    try:
        print("loading remote embeddings ...", flush=True)
        t0 = time.time()
        vecs = embed_texts([c["text"] for c in CHUNKS])
        DOC_VEC = vecs
        VEC_DIM = len(vecs[0]) if vecs else 0
        _VEC_READY.set()
        print(f"embeddings ready: {len(vecs)} x {VEC_DIM} in {time.time() - t0:.1f}s", flush=True)
        _save_vec(vecs, VEC_DIM)
    except Exception as exc:  # 远端不可达/鉴权失败/模型名错：降级纯 BM25，不阻断服务
        _VEC_ERROR = str(exc)[:200]
        DOC_VEC = None
        print(f"[warn] embedding 初始化失败，降级为纯 BM25：{exc}", flush=True)


def dense_ok():
    return bool(DENSE_OK and _VEC_READY.is_set())


def dense_status():
    if not DENSE_OK:
        return "off"
    if _VEC_READY.is_set():
        return "ready"
    return "error" if _VEC_ERROR else "loading"


def wait_dense(timeout=600):
    """等后台预热结束，主要给 eval.py 用，避免把降级档指标误当成混合检索指标。"""
    if DENSE_OK:
        _VEC_READY.wait(timeout)
    return dense_ok()


if DENSE_OK:
    if os.environ.get("EMB_WARMUP", "bg").strip().lower() == "sync":
        _warmup()
    else:
        # 后台预热：端口先起来，托管平台不会因为编码 8000 段而判部署超时
        threading.Thread(target=_warmup, daemon=True).start()


def _cos(qv):
    if _SUMPROD:
        return [math.sumprod(qv, dv) for dv in DOC_VEC]
    return [sum(a * b for a, b in zip(qv, dv)) for dv in DOC_VEC]


def grams_cov(q, chunk):
    qg, tg = set(grams(q)), set(grams(chunk["text"]))
    return len(qg & tg) / len(qg) if qg else 0.0


def bm25(q):
    qg = set(grams(q))
    scores = [0.0] * N
    for w in qg:
        post = POST.get(w)
        if not post:
            continue
        df = len(post)
        idf = math.log(1 + (N - df + 0.5) / (df + 0.5))
        for v in post:
            i = v >> 8
            f = v & 255
            scores[i] += idf * f * 2.2 / (f + 1.2 * (1 - 0.75 + 0.75 * DLEN[i] / AVG))
    return scores


def _norm(xs):
    lo, hi = min(xs), max(xs)
    return [(x - lo) / (hi - lo) if hi - lo > 1e-9 else 0.0 for x in xs]


def _query_vec(q):
    if not dense_ok():
        return None
    try:
        # 单条查询单独设超时：机器被别的任务占满 GPU 时，宁可这一次退回纯 BM25，
        # 也不要让整个请求跟着卡几十秒（建库时用默认 60 秒）。
        return embed_texts([q], timeout=EMB_QUERY_TIMEOUT)[0]
    except Exception:
        return None  # 单次 embedding 抖动：本次请求降级纯 BM25


def retrieve(q, qv=None, k=None, b=None):
    if k is None:
        k = TOP_K
    if b is None:
        b = bm25(q)
    if qv is None:
        qv = _query_vec(q)
    if dense_ok() and qv is not None:
        d = _cos(qv)
        nb, nd = _norm(b), _norm(d)
        fused = [W_BM25 * nb[i] + W_DENSE * nd[i] for i in range(N)]
    else:
        fused = b
    order = sorted(range(N), key=lambda i: -fused[i])[:k]
    return [(CHUNKS[i], fused[i]) for i in order]


def gated(q, qv=None, b=None, top1_text=None, top_texts=None):
    if b is None:
        b = bm25(q)
    span = max(1, int(CFG.get("cov_span", 1)))
    # 文档库模式（cov_span>1）：只用“跨段字面覆盖”判，不看 BM25/向量阈值。
    # 原因是给整库 8000 段标的阈值放到 77 段说明书上会偏严——典型文档问答里
    # “怎么换一个新领域？”这类改写题 BM25 只有 15、向量又不像，但 top3 里明明有答案。
    # 整库实例仍走下面的双阈值 + top1 覆盖率，行为不变。
    if span > 1:
        texts = top_texts[:span] if top_texts else [c["text"] for c, _ in retrieve(q, qv, k=span, b=b)]
        return max(idf_cov(q, t) for t in texts) < EX_COV_TH
    if qv is None:
        qv = _query_vec(q)
    weak = max(b) < BM25_TH
    if dense_ok() and qv is not None:
        weak = weak and max(_cos(qv)) < DENSE_TH
    if weak:
        return True
    # 词面兜底：语义近但资料里没有答案的题，靠 IDF 覆盖率再挡一次。
    # 混合检索下这是补刀（向量阈值几乎挡不住跨领域的“近义题”），纯 BM25 档下是唯一信号。
    if top1_text is None:
        top1_text = retrieve(q, qv, k=1, b=b)[0][0]["text"]
    return idf_cov(q, top1_text) < EX_COV_TH


# ---------------- 远端 LLM（OpenAI 兼容 / Ollama 原生） ----------------
# 本机 Ollama 的 /v1 兼容层不认 think:false，思考型模型会把额度烧在推理上：
# 同一句话走原生 /api/chat 关掉思考是 0.8 秒出正文，走 /v1 要十几秒还可能是空串。
# 所以给本机模型留一个开关：LLM_NATIVE=1 时改走 /api/chat。
def call_llm(messages, max_new=128):
    if not (LLM_BASE and LLM_KEY and LLM_MODEL):
        raise RuntimeError("LLM 环境变量未配置（LLM_BASE / LLM_KEY / LLM_MODEL）")
    if _num("LLM_NATIVE", 0) > 0:
        payload = {
            "model": LLM_MODEL,
            "messages": messages,
            "stream": False,
            "think": False,
            # 常驻显存：不给 keep_alive 的话 Ollama 闲几分钟就卸载，下一个提问先吃 40–60 秒冷启动，
            # 在被人抢 GPU 的机器上直接超时熔断，看起来像“答不出”。
            "keep_alive": int(CFG.get("llm_keep_alive", -1)),
            "options": {"temperature": 0.0, "num_predict": max_new},
        }
        data = _post_json(_native_chat_url(), payload, LLM_KEY,
                          timeout=int(CFG.get("llm_timeout", 120)))
        txt = ((data.get("message") or {}).get("content") or "").strip()
    else:
        payload = {
            "model": LLM_MODEL,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": max_new,
            "stream": False,
        }
        data = _post_json(LLM_BASE + "/chat/completions", payload, LLM_KEY,
                          timeout=int(CFG.get("llm_timeout", 120)))
        txt = (data["choices"][0]["message"].get("content") or "").strip()
    # 空输出基本不是「资料里没有」，而是思考/推理把 token 额度吃光了（Qwen3 系常见）。
    # 换 4 倍额度再问一次，别让用户白等一场还拿到一句拒答。
    if not txt and max_new < 512:
        return call_llm(messages, max_new=max_new * 4)
    return txt


def parse_json(text):
    """从模型输出里兜底提取 JSON：收集所有 {...} 候选，从后往前试解析。"""
    if not text:
        return {}
    candidates = re.findall(r"\{.*?\}", text, re.S)
    m = re.search(r"\{.*\}", text, re.S)
    if m and m.group(0) not in candidates:
        candidates.append(m.group(0))
    for c in reversed(candidates):
        try:
            return json.loads(c)
        except Exception:
            continue
    return {}


def clean(s):
    return re.sub(r"[\s，。、,.;；:：]", "", s or "")


_SENT = re.compile(r"[^。！？；!?;\n]+[。！？；!?;]?")


def idf_cov(q, text):
    """IDF 加权字面覆盖率：常用字（的、是、什么）权重低，专名（爬行垫、以太币）权重高。
    比纯字符重合更能区分“问的是语料里的事”和“问的根本不在语料里”。"""
    qg = set(grams(q))
    tg = set(grams(text or ""))
    num = den = 0.0
    for g in qg:
        w = math.log(1 + N / (DF.get(g, 0) + 0.5))
        den += w
        if g in tg:
            num += w
    return num / den if den else 0.0


def best_sentence(q, text):
    """从段落里挑与问题最相关的一句：IDF 覆盖率最高，同分取更短的。
    返回 (句子, 覆盖率)。"""
    best, best_score, best_cov = "", -1.0, 0.0
    for s in _SENT.findall(text or ""):
        s = s.strip()
        if len(s) < 6:
            continue
        cov = idf_cov(q, s)
        score = cov - 0.002 * max(0, len(s) - 80)
        if score > best_score:
            best, best_score, best_cov = s, score, cov
    return best, best_cov


def supports(ans, text):
    a, t = clean(ans), clean(text)
    if not a:
        return False
    if a in t:
        return True
    nums = re.findall(r"\d+", a)
    if nums and all(n in t for n in nums):
        return True
    # 收紧：最长公共片段至少 8 个字符才算有支撑，避免把无关段落误判为引用
    return difflib.SequenceMatcher(None, a, t).find_longest_match(0, len(a), 0, len(t)).size >= 8


def soft_supports(ans, text, th=0.85):
    """改写型答案的宽松支撑：数字必须全对上，答案用词在段落里的 IDF 加权覆盖 ≥ 0.85。

    命令、参数这类答案几乎不可能逐字照抄（反斜杠、占位符都会变），但用词覆盖很高，
    按这条判能把“确实是这段里的东西”认下来，同时保持“数字不能凭空来”。"""
    a = clean(ans)
    if len(a) < 8:
        return False
    t = clean(text)
    for n in re.findall(r"\d+", a):
        if n not in t:
            return False
    return idf_cov(ans, text) >= th


# ---------------- 运行计数（本次进程 + 跨重启累计） ----------------
# 不引 Prometheus，只记够用的几个量：问了多少、拒了多少、走哪条路、多慢。
# _STATS 是本次进程的计数（重启清零）；_TOTALS 另外落盘到 stats_total.json（STATS_FILE 可覆盖），
# 重启后接着累——watchdog 重启或每天开机不再把作品集卡片上的「已答 N 问」抹成 0。落盘失败不影响问答。
_STARTED = time.time()
_STAT_LOCK = threading.Lock()
_STATS = {
    "asks": 0,
    "answered": 0,
    "refused": 0,
    "extract_calls": 0,
    "latency_sum": 0.0,
    "latency_max": 0.0,
    "by_mode": {},
}


def _stats_path():
    """累计计数落盘位置。默认实例留在项目根目录（历史数据不断档）；
    额外实例各写各的 instances/<name>/stats_total.json，免得两个知识库的计数混在一起。"""
    env = os.environ.get("STATS_FILE")
    if env:
        return env
    if INSTANCE != "portfolio" and os.path.isdir(INST_DIR):
        return os.path.join(INST_DIR, "stats_total.json")
    return os.path.join(BASE, "stats_total.json")


def _empty_totals():
    return {
        "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "asks": 0,
        "answered": 0,
        "refused": 0,
        "extract_calls": 0,
        "latency_sum": 0.0,
        "latency_max": 0.0,
        "by_mode": {},
    }


def _load_totals():
    """读累计计数；文件缺失/损坏都当从零开始，不让统计拖垮服务。"""
    t = _empty_totals()
    try:
        with open(_stats_path(), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            if isinstance(d.get("since"), str) and d["since"]:
                t["since"] = d["since"]
            if isinstance(d.get("by_mode"), dict):
                t["by_mode"] = {str(k): int(v) for k, v in d["by_mode"].items()
                                if isinstance(v, (int, float)) and not isinstance(v, bool)}
            for k in ("asks", "answered", "refused", "extract_calls"):
                if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool):
                    t[k] = int(d[k])
            for k in ("latency_sum", "latency_max"):
                if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool):
                    t[k] = float(d[k])
    except Exception:
        pass
    return t


def _save_totals_locked():
    """写盘：先写临时文件再 os.replace，避免半截 JSON。调用方须已持 _STAT_LOCK。"""
    try:
        p = _stats_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_TOTALS, f, ensure_ascii=False)
        os.replace(tmp, p)
    except Exception:
        pass


_TOTALS = _load_totals()
if not os.path.exists(_stats_path()):
    with _STAT_LOCK:
        _save_totals_locked()  # 首次启动就落一个 since 锚点


def _record(out):
    lat = float(out.get("latency_s") or 0.0)
    mode = out.get("mode") or "unknown"
    refused = bool(out.get("refused"))
    with _STAT_LOCK:
        for s in (_STATS, _TOTALS):
            s["asks"] += 1
            s["latency_sum"] += lat
            s["latency_max"] = max(s["latency_max"], lat)
            s["by_mode"][mode] = s["by_mode"].get(mode, 0) + 1
            if refused:
                s["refused"] += 1
            else:
                s["answered"] += 1
        _save_totals_locked()


def _bump_extract():
    with _STAT_LOCK:
        _STATS["extract_calls"] += 1
        _TOTALS["extract_calls"] += 1
        _save_totals_locked()


class ExtractReq(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class AskReq(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@app.get("/meta")
def meta():
    """前端启动时读取：实例名、标题、副标题、示例输入。换实例前端文案自动跟着变。"""
    return {
        "instance": INSTANCE,
        "title": CFG["title"],
        "subtitle": CFG["subtitle"],
        "samples": CFG.get("samples") or {},
        "hero": CFG.get("hero") or "",
        "examples": CFG.get("examples") or [],
        "metrics": CFG.get("metrics") or [],
        "links": CFG.get("links") or [],
        "refusal": REFUSAL,
        "paragraphs": N,
        "llm": llm_ready(),
        "instances": _MOUNTED,
    }


@app.get("/health")
def health():
    return {
        "ok": True,
        "instance": INSTANCE,
        "title": CFG["title"],
        "paragraphs": N,
        "llm_configured": llm_configured(),
        "llm_model": LLM_MODEL,
        "llm_ready": llm_ready(),
        "llm_status": llm_status(),
        "llm_error": _LLM_ERR,
        "answer_mode": "llm" if llm_ready() else "extractive",
        "dense_configured": DENSE_OK,
        "dense_status": dense_status(),
        "dense_dim": VEC_DIM,
        "dense_error": _VEC_ERROR,
        "emb_model": EMB_MODEL,
        "top_k": TOP_K,
        "bm25_th": BM25_TH,
        "dense_th": DENSE_TH,
        "ex_cov_th": EX_COV_TH,
        "auth_required": bool(API_KEYS),
        "rate_per_min": RATE_PER_MIN,
    }


@app.get("/stats")
def stats():
    """只读的运行计数：作品集里展示“已经答过多少”，也方便自己看拒答比例。
    顶层字段是累计值（跨重启，落盘 stats_total.json）；session 是本次进程的计数。"""
    with _STAT_LOCK:
        sess = dict(_STATS, by_mode=dict(_STATS["by_mode"]))
        tot = dict(_TOTALS, by_mode=dict(_TOTALS["by_mode"]))

    def _view(s):
        asks = s["asks"]
        return {
            "asks": asks,
            "answered": s["answered"],
            "refused": s["refused"],
            "refusal_rate": round(s["refused"] / asks, 3) if asks else 0.0,
            "by_mode": s["by_mode"],
            "extract_calls": s["extract_calls"],
            "avg_latency_s": round(s["latency_sum"] / asks, 3) if asks else 0.0,
            "max_latency_s": round(s["latency_max"], 3),
        }

    out = {"uptime_s": round(time.time() - _STARTED, 1)}
    out.update(_view(tot))
    out["since"] = tot["since"]
    out["session"] = _view(sess)
    out["scope"] = "cumulative since 'since' (persisted in stats_total.json); session = this process only"
    return out


@app.post("/extract")
@app.post("/v1/extract")
def extract(req: ExtractReq, request: Request):
    _guard(request)
    _bump_extract()
    t0 = time.time()
    if not llm_ready():
        return {"entities": {}, "raw": "", "mode": "unavailable",
                "error": "实体抽取需要生成模型，当前不可用（问答页仍可用抽取式回答）",
                "latency_s": round(time.time() - t0, 3)}
    try:
        raw = call_llm(
            [{"role": "system", "content": CFG["ner_sys"]}, {"role": "user", "content": req.text}],
            max_new=128,
        )
        data = parse_json(raw)
        if not isinstance(data, dict):
            data = {}
        return {"entities": data, "raw": raw.strip()[:300], "mode": "llm",
                "latency_s": round(time.time() - t0, 3)}
    except Exception:
        return {"entities": {}, "raw": "", "mode": "error", "error": "模型服务暂不可用，请稍后再试",
                "latency_s": round(time.time() - t0, 3)}


def _answer(req: AskReq, request: Request):
    _guard(request)
    t0 = time.time()
    qv = _query_vec(req.question)
    b = bm25(req.question)          # 只算一次 BM25，供检索与门控共用
    hits = retrieve(req.question, qv, b=b)
    if gated(req.question, qv, b=b, top1_text=hits[0][0]["text"],
             top_texts=[c["text"] for c, _ in hits]):
        return {
            "answer": REFUSAL,
            "citations": [],
            "refused": True,
            "mode": "gate",
            "sources": [{"pid": c["pid"], "text": c["text"][:160]} for c, _ in hits],
            "latency_s": round(time.time() - t0, 3),
        }

    def extractive(note=""):
        """无 LLM 或调用失败：直接用最相关的原句作答，答案必在语料里，引用不会空挂。
        再加一道字面覆盖率门控——超纲问题在这一档最容易“硬答”，必须挡掉。"""
        top = hits[0][0]
        best, best_cov = best_sentence(req.question, top["text"])
        if not best:                       # 段落太短没有可当答案的句子
            best, best_cov = top["text"][:80], 0.0
        if best_cov < EX_COV_TH:
            return {
                "answer": REFUSAL,
                "citations": [],
                "refused": True,
                "mode": "gate",
                "note": f"检索到的最相关段落与问题字面重合 {best_cov:.2f}，低于阈值 {EX_COV_TH}",
                "sources": [{"pid": top["pid"], "text": top["text"][:160]}],
                "latency_s": round(time.time() - t0, 3),
            }
        out = {
            "answer": best,
            "citations": [1],
            "refused": False,
            "mode": "extractive",
            "sources": [{"pid": top["pid"], "text": top["text"][:200]}],
            "latency_s": round(time.time() - t0, 3),
        }
        if note:
            out["note"] = note
        return out

    if not llm_ready():
        return extractive("未配置或不可用生成模型，当前为抽取式回答（直接返回语料原句）")

    ctx = "\n".join(f"[{i+1}] {c['text']}" for i, (c, _) in enumerate(hits))
    try:
        raw = call_llm(
            [{"role": "system", "content": CFG["ask_sys"]},
             {"role": "user", "content": f"【资料】\n{ctx}\n\n【问题】{req.question}"}],
            max_new=int(CFG.get("answer_max_new", 192)),
        )
        o = parse_json(raw)
        ans = str(o.get("answer", "")).strip() if isinstance(o, dict) else ""
        cit_raw = o.get("citations", []) if isinstance(o, dict) else []

        cit = []
        for x in cit_raw:
            try:
                i = int(x)
                if 1 <= i <= len(hits):
                    cit.append(i)
            except Exception:
                pass
        cit = [i for i in cit if supports(ans, hits[i - 1][0]["text"])]
        if not cit:
            cit = [i + 1 for i, (c, _) in enumerate(hits) if supports(ans, c["text"])]
        if not cit:
            cit = [i + 1 for i, (c, _) in enumerate(hits) if soft_supports(ans, c["text"])]
        if not cit and ans and ans != REFUSAL:
            # 模型确实答了话，只是改写成自己的句子、没有哪段能逐字撑住引用。
            # 这时候甩一句“文档里没有”最糟：用户问的明明是文档里有的东西。
            # 退一步——从它指的那段（没指就用最相关的）摘一句原文，走抽取式，引用仍然是真的。
            pick = 1
            for x in cit_raw:
                try:
                    i = int(x)
                    if 1 <= i <= len(hits):
                        pick = i
                except Exception:
                    pass
            sent, cov = best_sentence(req.question, hits[pick - 1][0]["text"])
            if sent and cov >= 0.2:
                return {
                    "answer": sent,
                    "citations": [pick],
                    "refused": False,
                    "mode": "extractive",
                    "sources": [{"pid": hits[pick - 1][0]["pid"], "text": hits[pick - 1][0]["text"][:200]}],
                    "latency_s": round(time.time() - t0, 3),
                    "note": "生成结果不是原文，已从引用段落摘原句作答",
                }
        if not cit:
            ans = REFUSAL

        return {
            "answer": ans,
            "citations": cit,
            "refused": ans == REFUSAL,
            "mode": "llm",
            "sources": [{"pid": hits[i - 1][0]["pid"], "text": hits[i - 1][0]["text"][:200]} for i in cit],
            "latency_s": round(time.time() - t0, 3),
        }
    except Exception as exc:
        # 远端抖动不把用户挡在门外：退回抽取式，同时熔断，后续请求不再白等超时
        global _LLM_OK, _LLM_ERR, _LLM_CHECKED
        _LLM_OK, _LLM_ERR, _LLM_CHECKED = False, str(exc)[:160], time.time()
        return extractive("生成模型调用失败，已退回抽取式回答")


@app.post("/ask")
@app.post("/v1/ask")
def ask(req: AskReq, request: Request):
    out = _answer(req, request)
    # 看护脚本的预热请求带 X-Warmup: 1，不计入“答过多少”，免得指标虚高。
    if request.headers.get("x-warmup") != "1":
        _record(out)
    return out


@app.get("/")
def index():
    return FileResponse(_path(CFG["static"]))


# ---------------- 多实例：一个进程、一条隧道、按路径切换知识库 ----------------
# 同一条公网隧道里再挂几个知识库：默认实例仍在 /，额外实例在 /i/<name>/。
# 每个实例都是把 app.py 再当模板加载一次，语料、阈值、文案、统计各自独立。
_EXTRA_ENV = "EXTRA_INSTANCES"
_TH_ENV = ("BM25_TH", "DENSE_TH", "EX_COV_TH")


def _load_instance(name):
    """以独立模块名再加载一次 app.py，拿到该实例自己的 CFG / 语料 / 统计。

    门控阈值（BM25_TH / DENSE_TH / EX_COV_TH）在这里临时清掉环境变量：
    它们是进程级覆盖，本是为单实例部署准备的；挂载进来的第二实例语料小得多，
    BM25 分数天然偏低，套用主实例的阈值会把在纲问题全拒掉。清掉后按实例自己
    config.json 的阈值走——多实例场景下「每个实例阈值各自独立」才是对的。
    """
    old = os.environ.get("INSTANCE")
    # 注意：置空而不是删除。子模块 import 时会读 .env，只有「键已存在」它才不会写回来；
    # 空串对 _num() 就等于「不覆盖，用实例配置」。
    saved = {k: os.environ.get(k) for k in _TH_ENV}
    for k in _TH_ENV:
        os.environ[k] = ""
    os.environ["INSTANCE"] = name
    try:
        spec = importlib.util.spec_from_file_location(f"_inst_{name}", os.path.join(BASE, "app.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod      # 先注册再执行，dataclass/自引用才安全
        spec.loader.exec_module(mod)
    finally:
        if old is None:
            os.environ.pop("INSTANCE", None)
        else:
            os.environ["INSTANCE"] = old
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return mod


@app.get("/i")
def list_instances():
    """有哪些知识库可切换。前端和站点卡片都读这里，不用改代码就知道多了一个实例。"""
    return {"current": INSTANCE, "instances": _MOUNTED}


# 只在被 uvicorn / 测试当作 "app" 导入的这一份上挂载；子实例自己的 __name__ 是 _inst_<name>，
# 不会再挂一轮，避免无限递归。EXTRA_INSTANCES 设成空串可整体关掉（单测/离线脚本用）。
if __name__ == "app":
    for _name in [x.strip() for x in os.environ.get(_EXTRA_ENV, "selfdoc").split(",") if x.strip()]:
        if _name == INSTANCE or not os.path.isdir(os.path.join(BASE, "instances", _name)):
            continue
        try:
            _sub = _load_instance(_name)
        except Exception as exc:          # 额外实例起不来不能拖垮主实例
            print(f"[warn] 实例 {_name} 挂载失败：{exc}", flush=True)
            continue
        app.mount(f"/i/{_name}", _sub.app)
        _MOUNTED.append({
            "name": _name,
            "title": str(_sub.CFG["title"]),
            "paragraphs": _sub.N,
            "path": f"/i/{_name}/",
        })
        print(f"已挂载实例 {_name} → /i/{_name}/（{_sub.N} 段）", flush=True)