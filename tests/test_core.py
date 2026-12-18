"""核心逻辑单测：不联网、不调模型，只吃仓库里的语料与问题集。

跑法：python -m unittest discover -s tests -v
CI 的 unit job 用同一命令；这里把 LLM/EMB 全置空，走纯 BM25 档，保证结果可复现。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

# 必须在 import app 之前：把模型相关配置清空，避免单测去连本机 Ollama 或远端接口。
for _k in ("EMB_BASE", "EMB_MODEL", "EMB_KEY", "LLM_BASE", "LLM_KEY", "LLM_MODEL"):
    os.environ[_k] = ""
# 单测锚定默认实例：shell 里残留的 INSTANCE（比如刚跑完 selfdoc）不该改变断言；
# 多实例切换由 TestInstances 里另起子进程验证。
os.environ["INSTANCE"] = "portfolio"
# 同进程多实例挂载默认是开的（线上要靠它一条隧道跑多个知识库），单测里关掉：
# 否则每跑一次单测都会多加载一份实例，慢且与断言无关；挂载本身另起子进程验证。
os.environ["EXTRA_INSTANCES"] = ""
# 统计文件也指到临时目录：单测里 _record 会写盘，绝不能污染仓库根目录（或本机正在跑的计数）。
os.environ["STATS_FILE"] = os.path.join(tempfile.mkdtemp(prefix="rag-stats-"), "stats_total.json")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app  # noqa: E402


def _questions():
    with open(os.path.join(ROOT, "rag", "questions.jsonl"), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class TestGrams(unittest.TestCase):
    def test_chars_plus_bigrams(self):
        self.assertEqual(app.grams("以太币"), ["以", "太", "币", "以太", "太币"])

    def test_whitespace_removed(self):
        self.assertEqual(app.grams(" 以太 币 "), app.grams("以太币"))

    def test_empty(self):
        self.assertEqual(app.grams(""), [])
        self.assertEqual(app.grams(None), [])


class TestBm25(unittest.TestCase):
    def test_scores_shape(self):
        scores = app.bm25("以太币")
        self.assertEqual(len(scores), app.N)
        self.assertTrue(all(s >= 0 for s in scores))
        self.assertGreater(max(scores), 0)

    def test_top1_on_known_question(self):
        # 这两题在纯 BM25 档下 top1 稳定命中 gold，属回归锚点：改动分词/权重时先看它们。
        for q in ("以太币最新价格", "讨鬼传极一共几章"):
            hits = app.retrieve(q, k=1)
            gold = next(x for x in _questions() if x["question"] == q)["gold_pid"]
            self.assertEqual(hits[0][0]["pid"], gold, q)

    def test_hit_text_mentions_term(self):
        text = app.retrieve("爬行垫什么材质的好？", k=1)[0][0]["text"]
        self.assertIn("爬行垫", text)


class TestGate(unittest.TestCase):
    """门控是本项目的产品特征，锁住“该拒的拒、该答的答”。"""

    def setUp(self):
        if app.dense_ok():
            self.skipTest("单测固定跑纯 BM25 档，不覆盖混合检索")

    def test_offtopic_refused(self):
        self.assertTrue(app.gated("量子计算机的制冷方案是什么"))

    def test_nonsense_refused(self):
        self.assertTrue(app.gated("火星基地的氧气循环系统怎么设计"))

    def test_incorpus_passes(self):
        self.assertFalse(app.gated("爬行垫什么材质的好？"))
        self.assertFalse(app.gated("以太币最新价格"))

    def test_threshold_flip(self):
        # 同一个问题，把阈值抬到 1.01 必然判弱，确认门控确实读了阈值而不是恒返回 False。
        old = app.BM25_TH
        app.BM25_TH = 1e9
        try:
            self.assertTrue(app.gated("爬行垫什么材质的好？"))
        finally:
            app.BM25_TH = old


class TestCoverage(unittest.TestCase):
    def test_idf_cov_high_on_same_text(self):
        text = "XPE爬行垫是品质较好的爬行垫，韩国进口爬行垫都是这种爬行垫。"
        cov = app.idf_cov("爬行垫什么材质的好？", text)
        self.assertGreater(cov, app.EX_COV_TH)
        self.assertLess(cov, 1.0)

    def test_idf_cov_low_on_unrelated(self):
        self.assertLess(app.idf_cov("爬行垫什么材质的好？", "今天天气不错，适合出门散步。"), 0.1)

    def test_best_sentence(self):
        text = "公司昨天发布了新财报。XPE爬行垫是品质较好的爬行垫。今天下雨。"
        sent, cov = app.best_sentence("爬行垫什么材质的好？", text)
        self.assertIn("爬行垫", sent)
        self.assertGreater(cov, app.EX_COV_TH)


class TestSupports(unittest.TestCase):
    TEXT = "以太币最新价格是407.10美元，较昨日上涨1.2%。"

    def test_substring(self):
        self.assertTrue(app.supports("407.10美元", self.TEXT))

    def test_number_grounded(self):
        self.assertTrue(app.supports("最新价 407.10 美元", self.TEXT))

    def test_unrelated_rejected(self):
        self.assertFalse(app.supports("量子计算机需要接近绝对零度的制冷", self.TEXT))

    def test_empty_answer(self):
        self.assertFalse(app.supports("", self.TEXT))


class TestParseJson(unittest.TestCase):
    def test_fenced(self):
        raw = '```json\n{"name": ["张三"], "city": ["北京"]}\n```'
        self.assertEqual(app.parse_json(raw), {"name": ["张三"], "city": ["北京"]})

    def test_with_prose_around(self):
        raw = '结果如下：{"org": ["清华大学"]} 以上是抽取结果。'
        self.assertEqual(app.parse_json(raw), {"org": ["清华大学"]})

    def test_garbage(self):
        self.assertEqual(app.parse_json("模型没吐 JSON"), {})
        self.assertEqual(app.parse_json(""), {})


class TestClean(unittest.TestCase):
    def test_strip_punct_and_space(self):
        self.assertEqual(app.clean("a， b。c、d"), "abcd")
        self.assertEqual(app.clean(None), "")


class TestStats(unittest.TestCase):
    def test_record_then_snapshot(self):
        before = app.stats()["asks"]
        app._record({"mode": "gate", "refused": True, "latency_s": 0.01})
        app._record({"mode": "llm", "refused": False, "latency_s": 0.50})
        s = app.stats()
        self.assertEqual(s["asks"], before + 2)
        self.assertGreaterEqual(s["refused"], 1)
        self.assertGreaterEqual(s["by_mode"].get("llm", 0), 1)
        self.assertGreater(s["avg_latency_s"], 0)
        self.assertIn("cumulative", s["scope"])
        self.assertTrue(s["since"])
        self.assertEqual(s["session"]["asks"], 2)  # 本次进程内就记了这两条

    def test_totals_persist_across_reload(self):
        app._record({"mode": "llm", "refused": False, "latency_s": 0.25})
        s1 = app.stats()
        with open(app._stats_path(), encoding="utf-8") as f:
            disk = json.load(f)
        self.assertEqual(disk["asks"], s1["asks"])
        self.assertEqual(disk["by_mode"], s1["by_mode"])
        self.assertEqual(disk["since"], s1["since"])
        t = app._load_totals()  # 相当于重启后重新读盘
        self.assertEqual(t["asks"], s1["asks"])
        self.assertEqual(t["answered"], s1["answered"])
        self.assertAlmostEqual(t["latency_sum"], app._TOTALS["latency_sum"], places=6)

    def test_corrupt_file_falls_back(self):
        p = app._stats_path()
        bak = p + ".baktest"
        os.replace(p, bak)
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write("{not json")
            t = app._load_totals()
            self.assertEqual(t["asks"], 0)
            self.assertEqual(t["by_mode"], {})
            self.assertTrue(t["since"])
        finally:
            os.replace(bak, p)


class TestMeta(unittest.TestCase):
    def test_meta_matches_corpus(self):
        m = app.meta()
        self.assertEqual(m["paragraphs"], app.N)
        self.assertTrue(m["title"])
        self.assertTrue(m["subtitle"])

    def test_health_shape(self):
        h = app.health()
        self.assertTrue(h["ok"])
        self.assertEqual(h["paragraphs"], app.N)
        self.assertIn(h["answer_mode"], ("llm", "extractive"))
        self.assertEqual(h["dense_status"], "off")


class TestInstances(unittest.TestCase):
    """多实例：示例二 selfdoc 只换语料 + 配置，app.py 不改一行。"""

    def test_selfdoc_files(self):
        inst = os.path.join(ROOT, "instances", "selfdoc")
        with open(os.path.join(inst, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        with open(os.path.join(inst, "corpus.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
        self.assertEqual(len(rows), 70)
        self.assertEqual(len({r["pid"] for r in rows}), len(rows))   # pid 不许撞
        self.assertEqual(cfg["title"], "仓库说明书 · 问就能用")
        self.assertEqual(cfg["refusal"], "文档里没有")
        self.assertEqual(len(cfg["examples"]), 4)
        with open(os.path.join(inst, "questions.jsonl"), encoding="utf-8") as f:
            qs = [json.loads(l) for l in f if l.strip()]
        pids = {r["pid"] for r in rows}
        for q in qs:
            self.assertTrue(q["gold_pid"] == "" or q["gold_pid"] in pids, q)

    def test_switch_instance_by_env(self):
        """子进程里 INSTANCE=selfdoc 跑一遍 app：段数、标题、拒答话术全跟着换。"""
        script = (
            "import json,sys;sys.path.insert(0,%r);import app;"
            "q1='watchdog 多久检查一次？';q2='埃菲尔铁塔有多高？';"
            "print(json.dumps({'instance':app.INSTANCE,'n':app.N,'title':app.CFG['title'],"
            "'refusal':app.REFUSAL,'examples':len(app.CFG.get('examples') or []),"
            "'gate_in':app.gated(q1,None,b=app.bm25(q1)),"
            "'gate_ood':app.gated(q2,None,b=app.bm25(q2)),"
            "'dense':app.dense_status()}))"
        ) % ROOT
        env = dict(os.environ)
        env["INSTANCE"] = "selfdoc"
        for k in ("BM25_TH", "DENSE_TH", "EX_COV_TH"):   # 让实例配置说话，不吃本机 .env
            env[k] = ""
        out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-600:])
        d = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(d["instance"], "selfdoc")
        self.assertEqual(d["n"], 70)
        self.assertEqual(d["title"], "仓库说明书 · 问就能用")
        self.assertEqual(d["refusal"], "文档里没有")
        self.assertEqual(d["examples"], 4)
        self.assertEqual(d["dense"], "off")
        self.assertFalse(d["gate_in"])     # 语料里有 → 放行
        self.assertTrue(d["gate_ood"])     # 语料里没有 → 拒答

    def test_vec_cache_isolation(self):
        """新实例的向量缓存只写实例目录：读可回退根目录旧缓存，写绝不盖根目录。"""
        with tempfile.TemporaryDirectory() as td:
            base = os.path.join(td, "repo")
            inst = os.path.join(base, "instances", "xx")
            os.makedirs(os.path.join(base, "rag"))
            os.makedirs(inst)
            root_vec = os.path.join(base, "rag", "doc_vec.f32")
            with open(root_vec, "wb") as f:
                f.write(b"x")
            # 模板默认 vec 名：实例、根目录都没有同名文件 → 读、写都指向实例目录
            self.assertEqual(app._vec_targets("doc_vec.f32", inst, base),
                             (os.path.join(inst, "doc_vec.f32"), os.path.join(inst, "doc_vec.f32")))
            # 新实例照抄默认配置的 rag/doc_vec.f32：读回退根目录旧缓存，写仍落实例目录
            self.assertEqual(app._vec_targets("rag/doc_vec.f32", inst, base),
                             (root_vec, os.path.join(inst, "rag", "doc_vec.f32")))
            # 实例自己已有缓存 → 读实例、写实例
            os.makedirs(os.path.join(inst, "rag"))
            inst_vec = os.path.join(inst, "rag", "doc_vec.f32")
            with open(inst_vec, "wb") as f:
                f.write(b"y")
            self.assertEqual(app._vec_targets("rag/doc_vec.f32", inst, base), (inst_vec, inst_vec))

    def test_extra_instance_mount(self):
        """一条隧道挂多个知识库：额外实例挂在 /i/<name>/，主实例照旧在 /。"""
        script = (
            "import json,sys;sys.path.insert(0,%r);import app;"
            "print(json.dumps({'mounted':app._MOUNTED,"
            "'paths':sorted({getattr(r,'path','') for r in app.app.routes})},ensure_ascii=False))"
        ) % ROOT
        env = dict(os.environ)
        env.pop("EXTRA_INSTANCES", None)        # 不设 = 走默认，把 selfdoc 挂上
        for k in ("BM25_TH", "DENSE_TH", "EX_COV_TH"):
            env[k] = ""
        out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8", timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr[-600:])
        d = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual([m["name"] for m in d["mounted"]], ["selfdoc"])
        self.assertEqual(d["mounted"][0]["path"], "/i/selfdoc/")
        self.assertEqual(d["mounted"][0]["paragraphs"], 70)
        self.assertIn("/i/selfdoc", d["paths"])
        self.assertIn("/i", d["paths"])
        self.assertIn("/ask", d["paths"])      # 主实例接口没被挤掉

    def test_extra_instance_off_switch(self):
        """EXTRA_INSTANCES 置空 = 单实例，离线脚本和单测不受影响。"""
        script = (
            "import json,sys;sys.path.insert(0,%r);import app;"
            "print(json.dumps({'mounted':app._MOUNTED}))"
        ) % ROOT
        env = dict(os.environ)
        env["EXTRA_INSTANCES"] = ""
        env["INSTANCE"] = "selfdoc"            # 小语料，跑得快，开关逻辑与实例无关
        out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-600:])
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1])["mounted"], [])

    def test_instance_path_and_cfg_override(self):
        old_dir = app.INST_DIR
        try:
            app.INST_DIR = os.path.join(ROOT, "instances", "selfdoc")
            # 实例目录有的文件优先
            self.assertEqual(os.path.normcase(app._path("corpus.jsonl")),
                             os.path.normcase(os.path.join(app.INST_DIR, "corpus.jsonl")))
            # 实例目录没放的文件回退到项目根
            self.assertEqual(os.path.normcase(app._path("static/index.html")),
                             os.path.normcase(os.path.join(ROOT, "static", "index.html")))
            cfg = app._load_cfg()
            self.assertEqual(cfg["title"], "仓库说明书 · 问就能用")
            self.assertEqual(cfg["questions"], "questions.jsonl")
            self.assertEqual(cfg["refusal"], "文档里没有")
        finally:
            app.INST_DIR = old_dir


if __name__ == "__main__":
    unittest.main(verbosity=2)