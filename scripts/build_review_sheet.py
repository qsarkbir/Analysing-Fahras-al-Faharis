#!/usr/bin/env python3
"""Build the cards of the stage 1 review sheet (printed pages and text excerpts).

Usage (from the repository root):
    python -I -X utf8 scripts/build_review_sheet.py OUT.json
"""
import csv
import importlib.util
import json
import re
import sys
from bisect import bisect_left
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location("stage1", ROOT / "scripts/stage1_build_items.py")
stage1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stage1)  # does not run main()

QUESTIONS = ROOT / "data/interim/stage1/review_questions.csv"
ITEMS = ROOT / "data/processed/items.csv"
REFS = ROOT / "data/processed/references.csv"

CUT_WORDS, PAGE_WORDS, SPAN_WORDS, SPAN_FULL, ITEM_WORDS, REF_WORDS = 45, 25, 25, 60, 35, 70

# markup to blank out (offsets stay); printed item numbers are not part of it
RE_MARKUP = re.compile(
    r"(?m)^### (?:\$DIC_BIB\$|\$+|\|+)|^#~:section:|^~~|^# |(?<![A-Za-z])ms\d+")
RE_TOKEN = re.compile(r"PageV\d+P\d+|(?:(?!PageV\d)\S)+")


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def ids(value):
    return [x.strip() for x in re.split(r"[;|]", value or "") if x.strip()]


class Text:
    """The body as a stream of words and page breaks with their character offsets."""

    def __init__(self):
        self.src = src = stage1.Source()
        plain = RE_MARKUP.sub(lambda m: " " * len(m.group()), src.text)
        self.tokens = []  # (offset, text, (vol, page) if page break else None, is_word)
        for m in RE_TOKEN.finditer(plain, src.off[src.body_start]):
            t = m.group()
            p = stage1.RE_PAGE.fullmatch(t)
            pb = (int(p.group(1)), int(p.group(2))) if p else None
            self.tokens.append((m.start(), t, pb, not pb and bool(stage1.RE_WORDCHAR.search(t))))
        self.pos = [t[0] for t in self.tokens]

    def index(self, off):
        return bisect_left(self.pos, off)

    def forward(self, i, n, stop=None):
        """End index after n words from token i."""
        stop = len(self.tokens) if stop is None else stop
        while i < stop and n:
            n -= self.tokens[i][3]
            i += 1
        return i

    def backward(self, i, n, stop=0):
        """Start index n words before token i."""
        while i > stop and n:
            i -= 1
            n -= self.tokens[i][3]
        return i

    def count(self, i, j):
        return sum(t[3] for t in self.tokens[i:j])

    def page_of(self, i, j, last=False):
        """Page of the first (or last) word in tokens[i:j]."""
        rng = range(j - 1, i - 1, -1) if last else range(i, j)
        k = next(k for k in rng if self.tokens[k][3])
        return self.src.page_at(self.tokens[k][0])

    def segs(self, i, j, cut=None):
        out, words = [], []

        def flush():
            if words:
                out.append(" ".join(words))
                words.clear()

        for k in range(i, j):
            if k == cut:
                flush()
                out.append({"cut": True})
            _, t, pb, _ = self.tokens[k]
            if pb:
                flush()
                out.append({"pb": f"{pb[0]}:{pb[1]}"})
            else:
                words.append(t)
        flush()
        return out


def place(vp, end=None):
    d = {"vol": vp[0], "page": vp[1]}
    if end and end != vp:
        d.update(vol_end=end[0], page_end=end[1])
    return d


def block(label, vp, num, segs):
    return {"label": label, "vol": vp[0], "page": vp[1], "num": num, "segs": segs}


def number_label(item):
    kind = {"person": "人物", "book": "書物"}.get(item["printed_series"])
    if not kind or not item["printed_number_raw"]:
        return ""
    n = item["printed_number_raw"]
    if item["printed_number_corrected"]:
        n += f"（{item['printed_number_corrected']}）"
    return f"{kind}{n}番{item['number_suffix']}"


class Cards:
    def __init__(self):
        self.tx = Text()
        self.items = {r["item_id"]: r for r in read_csv(ITEMS)}
        self.refs = {r["ref_id"]: r for r in read_csv(REFS)}
        self.decisions = {r["decision_id"]: r for r in read_csv(stage1.BOUNDARIES)}

    def bounds(self, row):
        a, b = int(row["char_start"]), int(row["char_end"])
        return self.tx.index(a), self.tx.index(b)

    def head_block(self, label, item_id, words):
        it = self.items[item_id]
        i, j = self.bounds(it)
        k = self.tx.forward(i, words, j)
        segs = self.tx.segs(i, k)
        if self.tx.count(k, j):
            segs.append("…")
        return block(label, self.tx.page_of(i, k), number_label(it), segs)

    def cut(self, bd):
        tx, src, d = self.tx, self.tx.src, self.decisions[bd]
        n = int(d["line_no"]) - 1
        line = src.lines[n]
        if stage1.RE_PAGE.fullmatch(line.strip()):  # bare page marker: cut after it
            off = src.off[n] + len(line)
        else:
            off = src.off[n] + line.index(d["anchor_ar"])
        c = tx.index(off)
        i, j = tx.backward(c, CUT_WORDS), tx.forward(c, CUT_WORDS)
        vp = tx.page_of(c, j)
        return place(vp), [block("本文", vp, "", tx.segs(i, j, cut=c))]

    def page(self, vol, pg):
        tx = self.tx
        m = next(k for k, t in enumerate(tx.tokens) if t[2] == (vol, pg))
        i, j = tx.backward(m, PAGE_WORDS), tx.forward(m + 1, PAGE_WORDS)
        after = tx.page_of(m + 1, j)
        vp = (vol, pg)
        return place(vp, after), [block("頁の境目", vp, "", tx.segs(i, j))]

    def span(self, item_id):
        tx, it = self.tx, self.items[item_id]
        i, j = self.bounds(it)
        start, end = tx.page_of(i, j), tx.page_of(i, j, last=True)
        num = number_label(it)
        if tx.count(i, j) < SPAN_FULL:
            blocks = [block("全文", start, num, tx.segs(i, j))]
        else:
            a, b = tx.forward(i, SPAN_WORDS, j), tx.backward(j, SPAN_WORDS, i)
            blocks = [block("始まり", start, num, tx.segs(i, a) + ["…"]),
                      block("終わり", end, num, ["…"] + tx.segs(b, j))]
        return place(start, end), blocks

    def ref(self, ref_id, others, editor_note=""):
        tx, r = self.tx, self.refs[ref_id]
        i, j = self.bounds(r)
        k = tx.forward(i, REF_WORDS, j)
        segs = tx.segs(i, k) + (["…"] if tx.count(k, j) else [])
        vp = tx.page_of(i, k)
        blocks = [block("参照の文", vp, "", segs)]
        if editor_note:
            blocks.append(block("校訂者の脚注", vp, "", [editor_note]))
        label = "候補" if r["resolution_status"] == "ambiguous" else "AIが選んだ行き先"
        targets = ids(r["target_item_id"])
        if not targets:
            raise SystemExit(f"ERROR: {ref_id} has no target item")
        blocks += [self.head_block(label, t, ITEM_WORDS) for t in targets]
        blocks += [self.head_block("ほかの候補", t, ITEM_WORDS) for t in others]
        return place(vp), blocks

    def card(self, q):
        kind, _, arg = q["show"].partition(":")
        if kind == "cut":
            where, blocks = self.cut(arg)
        elif kind == "page":
            where, blocks = self.page(*map(int, arg.split(":")))
        elif kind == "items":
            blocks = [self.head_block("項目", x, ITEM_WORDS) for x in ids(arg)]
            where = place((blocks[0]["vol"], blocks[0]["page"]))
        elif kind == "span":
            where, blocks = self.span(arg)
        elif kind == "ref":
            where, blocks = self.ref(arg, ids(q["other_items"]), q["editor_note"])
        elif kind == "none":
            # no text to show; an argument VOL:FIRST:LAST still says which pages to open
            v, a, b = (int(x) for x in arg.split(":"))
            where, blocks = place((v, a), (v, b)), []
        else:
            raise SystemExit(f"ERROR: {q['q_id']}: unknown show '{q['show']}'")
        return {"id": q["q_id"], "part": q["part"], "title": q["title_ja"], "look": q["look_ja"],
                "claim": q["claim_ja"], "options": [x for x in q["options"].split("|") if x],
                "place": where, "blocks": blocks}


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: build_review_sheet.py OUT.json")
    cards = Cards()
    rows = [json.dumps(cards.card(q), ensure_ascii=False, separators=(",", ":"))
            for q in read_csv(QUESTIONS)]
    Path(sys.argv[1]).write_bytes(("[\n" + ",\n".join(rows) + "\n]\n").encode("utf-8"))


if __name__ == "__main__":
    main()
