# -*- coding: utf-8 -*-
"""把一堆 md/txt 资料整理成实例语料 corpus.jsonl。

用法（在 deploy-api 目录下）：
    python build_corpus.py --src D:\\资料\\瑞丽文旅 --out instances/wenlv/corpus.jsonl
    python build_corpus.py --src 资料.md --out instances/wenlv/corpus.jsonl --max-chars 400
    python build_corpus.py --src README.md docs/清单.md --out instances/selfdoc/corpus.jsonl  # 一次给多份

规则：
  - 按空行切段，过短的段落与下一段合并，超过 max_chars 的再按句号切
  - 轻度清洗 Markdown 记号（标题井号、代码围栏、图片、链接地址保留文字）
  - pid 形如 "<文件名>-<序号>"，同一份资料重建时序号稳定（按文件名排序后编号）；
    多份资料里出现同名文件（如 README.md 与 instances/README.md）时，后出现的加目录名前缀（instances-README-1）
  - 输出 UTF-8 JSONL，每行 {"pid","text","source"}

注意：语料决定产品上限。要保证每个段落能独立读懂，别把整篇长文塞成一段。
"""
import argparse
import json
import os
import re
import sys

TEXT_EXT = {".md", ".markdown", ".txt"}


def clean_line(s):
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)          # 图片
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)      # 链接保留文字
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s)            # 标题井号
    s = re.sub(r"^\s*[-*+]\s+", "", s)                 # 列表符号
    s = re.sub(r"`{1,3}", "", s)                       # 行内/围栏代码记号
    s = re.sub(r"\*\*|__", "", s)                      # 粗体
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def split_sentences(text):
    """按中文句末标点切，保留标点；不切分英文小数点等场景。"""
    parts = re.split(r"(?<=[。！？；!?;])", text)
    return [p.strip() for p in parts if p.strip()]


def chunk_paragraphs(raw, max_chars):
    """先丢掉标题行（当分隔符用，避免标题文字被并进正文造成重复），
    再空行切段 → 短段合并 → 超长段按句子二次切分。"""
    raw = re.sub(r"(?m)^\s{0,3}#{1,6}.*$", "", raw)
    blocks = [b.strip() for b in re.split(r"\n\s*\n", raw) if b.strip()]
    out, buf = [], ""
    for b in blocks:
        lines = [clean_line(l) for l in b.splitlines()]
        b = " ".join([l for l in lines if l]).strip()
        if not b:
            continue
        if len(b) > max_chars:
            if buf:
                out.append(buf)
                buf = ""
            cur = ""
            for s in split_sentences(b):
                while len(s) > max_chars:      # 极端长句：硬切
                    if cur:
                        out.append(cur)
                        cur = ""
                    out.append(s[:max_chars])
                    s = s[max_chars:]
                if len(cur) + len(s) <= max_chars:
                    cur += s
                else:
                    out.append(cur)
                    cur = s
            if cur:
                out.append(cur)
            continue
        if len(buf) + len(b) <= max_chars:
            buf = (buf + " " + b).strip() if buf else b
        else:
            if buf:
                out.append(buf)
            buf = b
    if buf:
        out.append(buf)
    return [c for c in out if len(c) >= 8]


def iter_files(src):
    if os.path.isfile(src):
        return [src]
    found = []
    for root, _, files in os.walk(src):
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() in TEXT_EXT:
                found.append(os.path.join(root, fn))
    return sorted(found)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, nargs="+", help="资料文件或目录（递归 .md/.txt），可一次给多个")
    ap.add_argument("--out", required=True, help="输出 corpus.jsonl 路径")
    ap.add_argument("--max-chars", type=int, default=400, help="单段上限，默认 400")
    args = ap.parse_args()

    files = []
    for s in args.src:
        files.extend(iter_files(s))
    files = list(dict.fromkeys(files))          # 多份输入有重叠目录时去重，避免 pid 重复
    if not files:
        print("没有找到 .md/.txt 文件", file=sys.stderr)
        return 1

    def _src_label(path):
        try:
            return os.path.relpath(path, os.getcwd()).replace("\\", "/")
        except ValueError:                     # 跨盘符时相对路径不可用
            return os.path.basename(path)

    rows = []
    used_stems = set()
    for path in files:
        stem = os.path.splitext(os.path.basename(path))[0]
        if stem in used_stems:                     # 同名文件：用目录名消歧
            parent = os.path.basename(os.path.dirname(os.path.abspath(path)))
            cand, n = f"{parent}-{stem}", 2
            while cand in used_stems:
                cand, n = f"{parent}-{stem}-{n}", n + 1
            stem = cand
        used_stems.add(stem)
        with open(path, encoding="utf-8-sig", errors="ignore") as f:
            raw = f.read()
        chunks = chunk_paragraphs(raw, args.max_chars)
        for i, c in enumerate(chunks, 1):
            rows.append({"pid": f"{stem}-{i}", "text": c, "source": _src_label(path)})
        print(f"{stem}: {len(chunks)} 段")

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    avg = sum(len(r["text"]) for r in rows) / max(len(rows), 1)
    print(f"\n已写 {args.out}")
    print(f"段落 {len(rows)} ｜ 平均 {avg:.0f} 字 ｜ 最长 {max((len(r['text']) for r in rows), default=0)} 字")
    print("下一步：python eval.py 用同一实例的 questions.jsonl 跑回归（没有测试集就先手动问几十条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())