#!/usr/bin/env python3
"""Stage 1: item table, references, and boundary / numbering review lists.

Implements codebook v0.2, sections 5, 6 and 15. Standard library only.
Boundary judgements come from data/interim/corrections/stage1_boundaries.csv
(and, if present, reference_targets.csv); the script applies them, it does not make them.

Usage (from the repository root):
    python -I -X utf8 scripts/stage1_build_items.py

Outputs:
    data/processed/items.csv
    data/processed/references.csv
    data/processed/text_blocks.csv
    data/processed/teachers.csv
    data/interim/stage1/item_id_changes.csv
    data/interim/stage1/boundary_issues.csv
    data/interim/stage1/numbering_issues.csv
    data/interim/stage1/date_expression_counts.csv
    data/interim/stage1/stage1_summary.json
"""
import csv
import hashlib
import json
import re
from bisect import bisect_left, bisect_right
from collections import Counter
from pathlib import Path

CODEBOOK_VERSION = "0.2"
ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data/raw/1382Kattani.FahrasFaharis.Shamela0001037-ara1.completed.mARkdown"
OUT_PROCESSED = ROOT / "data/processed"
OUT_STAGE1 = ROOT / "data/interim/stage1"
CORRECTIONS = ROOT / "data/interim/corrections"
BOUNDARIES = CORRECTIONS / "stage1_boundaries.csv"
REF_TARGETS = CORRECTIONS / "reference_targets.csv"
ITEMS_V01 = OUT_STAGE1 / "items_v0.1.csv"  # frozen copy of the v0.1 items table

# --- heading patterns (codebook §5.1) ---------------------------------------
RE_SECTION = re.compile(r"^### (\|+) ?(.*)$")
RE_NUMBERED = re.compile(r"^### (\$DIC_BIB\$|\$\$?)\s+(?:ms\d+\s+)?(\d+)\s*(?:ms\d+\s*)?-\s*(.*)$")
RE_HAFIZ = re.compile(r"^### \$\$\$\$\s*(.*)$")
RE_REF = re.compile(r"^### \$\$\$(?!\$)\s*(.*)$")

# --- markup removal (codebook §5.4) -----------------------------------------
RE_PAGE = re.compile(r"PageV(\d+)P(\d+)")
RE_MILESTONE = re.compile(r"(?<![A-Za-z])ms\d+")
RE_FOOTNOTE = re.compile(r"\(\d+\)")
RE_TAG_NUMBERED = re.compile(r"^### (\$DIC_BIB\$|\$+)\s*(?:ms\d+\s+)?(?:\d+\s*(?:ms\d+\s*)?-)?")
RE_TAG_ONLY = re.compile(r"^### (\$DIC_BIB\$|\$+|\|+)")
RE_WORDCHAR = re.compile(r"\w")

YEAR_CUE_END = re.compile(r"(سنة|عام)\s*$")
REF_HEAD = re.compile(r"^\s*[^:،.()]{1,80}?\s*(\(\d+\))?\s*:")
REF_CUE = re.compile(r"انظر|سبق|تقدم")
REF_NAME_HINT = re.compile(r"^\s*[^.،:()\"]{2,80}?\s*\(\s*(?:و?انظر|سبق|تقدم)")
ROUTE_CUE = re.compile(r"أرويه|نرويه|أرويها|نرويها|أروي|نروي")
UNTAGGED_HEAD = re.compile(r"^# ([^:()\n]{2,60}?)\s*\(\d+\)\s*:")
RE_LINE_PREFIX = re.compile(r"(?m)^(~~|#~:section:|# )")
RE_HEADING_TAG = re.compile(r"(?m)^### (\$DIC_BIB\$|\$+|\|+)")
RE_DECIDED_NUMBER = re.compile(r"(?:# )?\d+\.?\s*(?:ب(?=\s*-))?\s*(?:-\s*)?")
RE_TRAILING_MARKUP = re.compile(r"(\s|PageV\d+P\d+|ms\d+)+$")
RE_TEACHER_NUMBER = re.compile(r"^\((\d+)([^\d)]*)\)\s*")
SENTENCE_END = re.compile(r"[.!؟][\s\"'”»)\]]*$")

ISSUE_KIND = {"continuation": "false_reference", "item": "untagged_item",
              "reference": "untagged_reference",
              "reference_continuation": "reference_continuation",
              "section_text": "section_text", "not_heading": "not_a_heading"}

AR_DIACRITICS = re.compile(r"[ً-ْٰـ]")


def norm(s):
    """Normalization for matching only (codebook §5.4); never stored."""
    s = AR_DIACRITICS.sub("", s)
    s = re.sub("[أإآٱ]", "ا", s)
    s = s.replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", s).strip()


def strip_markup(line, keep_number=False):
    """Remove mARkdown markup from one line, for display text and word counts."""
    if keep_number:
        line = RE_TAG_ONLY.sub("", line)
    else:
        line = RE_TAG_NUMBERED.sub("", line)
        line = RE_TAG_ONLY.sub("", line)
    line = RE_PAGE.sub(" ", line)
    line = RE_MILESTONE.sub(" ", line)
    line = re.sub(r"^(~~|#~:section:|# )", "", line)
    return line


def display(text):
    return re.sub(r"\s+", " ", RE_FOOTNOTE.sub(" ", text)).strip()


def word_count(text):
    return sum(1 for t in RE_FOOTNOTE.sub(" ", text).split() if RE_WORDCHAR.search(t))


def fail(msg):
    raise SystemExit(f"ERROR: {msg}")


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("true" if v is True else "false" if v is False else v)
                        for k, v in r.items()})


class Source:
    """The raw text with line offsets, page markers and markup-masked copies."""

    def __init__(self):
        self.raw_bytes = RAW.read_bytes()
        self.text = self.raw_bytes.decode("utf-8")
        assert "\r" not in self.text, "CR characters found; offsets assume LF line endings"
        self.lines = self.text.split("\n")
        self.off = []
        pos = 0
        for ln in self.lines:
            self.off.append(pos)
            pos += len(ln) + 1
        # Page markers: OpenITI places PageV..P... at the END of the page it closes,
        # so a character belongs to the first marker at or after it.
        self.markers = [(m.start(), int(m.group(1)), int(m.group(2)))
                        for m in RE_PAGE.finditer(self.text)]
        self.marker_pos = [m[0] for m in self.markers]
        self.body_start = next(i for i, ln in enumerate(self.lines)
                               if ln.startswith("#META#Header#End#")) + 1
        # self.plain: markup blanked out, offsets unchanged (self.words also drops footnotes)
        self.plain = list(self.text)
        for rx in (RE_PAGE, RE_MILESTONE, RE_LINE_PREFIX, RE_HEADING_TAG):
            for m in rx.finditer(self.text):
                self.blank(m.start(), m.end())

    def blank(self, a, b):
        for i in range(a, b):
            if self.plain[i] != "\n":
                self.plain[i] = " "

    def freeze(self):
        """Call after all item numbers have been blanked."""
        self.plain = "".join(self.plain)
        self.words = RE_FOOTNOTE.sub(lambda m: " " * len(m.group()), self.plain)

    def page_at(self, off):
        i = min(bisect_left(self.marker_pos, off), len(self.markers) - 1)
        return self.markers[i][1], self.markers[i][2]

    def line_of(self, off):
        """1-based file line of a character offset."""
        return bisect_right(self.off, off)

    def clean(self, a, b):
        return re.sub(r"\s+", " ", self.words[a:b]).strip()

    def extent(self, a, b):
        """Page, line and offset columns for the unit text[a:b]."""
        last = a + max(len(RE_TRAILING_MARKUP.sub("", self.text[a:b])) - 1, 0)
        vs, ps = self.page_at(a)
        ve, pe = self.page_at(last)
        end = a + len(self.text[a:b].rstrip())
        return {"char_start": a, "char_end": end, "vol_start": vs, "page_start": ps,
                "vol_end": ve, "page_end": pe, "line_start": self.line_of(a),
                "line_end": self.line_of(end - 1)}


# --- pass 1: classify lines ---------------------------------------------------
def classify_lines(src):
    ev = []
    for i in range(src.body_start, len(src.lines)):
        ln = src.lines[i]
        e = {"i": i, "line": ln, "kind": "text"}
        if not ln.strip():
            e["kind"] = "blank"
        elif m := RE_SECTION.match(ln):
            e.update(kind="section", level=len(m.group(1)), text=m.group(2).strip())
        elif m := RE_HAFIZ.match(ln):
            e.update(kind="hafiz", text=m.group(1))
        elif m := RE_REF.match(ln):
            e.update(kind="ref", text=m.group(1))
        elif m := RE_NUMBERED.match(ln):
            series = "book" if m.group(1) == "$DIC_BIB$" else "person"
            e.update(kind="numbered", series=series, number=int(m.group(2)),
                     rest=m.group(3), tag=m.group(1))
        elif ln.startswith("###"):
            e["kind"] = "unknown_heading"
        ev.append(e)
    return ev


def prev_content(ev, k):
    """Text of the nearest preceding line with content (markers stripped), and its record."""
    for j in range(k - 1, -1, -1):
        if ev[j]["kind"] == "blank":
            continue
        content = RE_MILESTONE.sub("", RE_PAGE.sub("", ev[j]["line"]))
        content = re.sub(r"^(~~|# )", "", content).rstrip()
        if content:
            return content, ev[j]
    return "", None


def reference_extent(ev, k):
    """Index after the last line of a reference starting on line k: following ~~ lines,
    including a page-marker-only line that interrupts them."""
    j = k + 1
    while j < len(ev):
        if ev[j]["line"].startswith("~~"):
            j += 1
        elif (RE_PAGE.fullmatch(ev[j]["line"].strip()) and j + 1 < len(ev)
              and ev[j + 1]["line"].startswith("~~")):
            j += 2
        else:
            break
    return j


def joined(ev, k, end_k):
    parts = [ev[k]["text"]] + [re.sub(r"^~~", "", ev[j]["line"]) for j in range(k + 1, end_k)]
    return " ".join(parts)


def split_rule(ev, k):
    """True if the line follows a page marker that interrupts an unfinished sentence."""
    j = k - 1
    while j >= 0 and ev[j]["kind"] == "blank":
        j -= 1
    if j < 0 or not re.search(r"PageV\d+P\d+\s*(ms\d+\s*)?$", ev[j]["line"]):
        return False
    content, pe = prev_content(ev, k)
    if pe is None or pe["kind"] == "section":
        return False
    return not SENTENCE_END.search(RE_FOOTNOTE.sub("", content).rstrip())


# --- pass 2: decide which headings start items (before the decision file) ------
def assign_roles(ev):
    for k, e in enumerate(ev):
        if e["kind"] == "numbered":
            if YEAR_CUE_END.search(prev_content(ev, k)[0]):
                e["role"], e["why"] = "continuation", "false_heading_year"
            else:
                e["role"] = "item_start"
        elif e["kind"] == "hafiz":
            e["role"] = "item_start"
        elif e["kind"] == "ref":
            _, pe = prev_content(ev, k)
            t = joined(ev, k, reference_extent(ev, k))
            if pe is not None and pe["kind"] == "numbered" and pe.get("role") == "item_start" \
                    and not display(strip_markup(pe["line"])):
                e["role"], e["why"] = "continuation", "mis_tagged_continuation"
            elif len(display(t)) <= 300 and REF_CUE.search(t) and (
                    REF_HEAD.match(t) or REF_NAME_HINT.match(t)):
                e["role"] = "reference"
            else:
                e["role"], e["why"] = "continuation", "split_midline"
        elif e["kind"] in ("section", "unknown_heading"):
            e["role"] = "boundary"
        else:
            e["role"] = "content"


def load_decisions(src):
    """Read the decision file; return {line index: [decisions sorted by column]}."""
    by_line = {}
    for d in read_csv(BOUNDARIES):
        i = int(d["line_no"]) - 1
        ident = f"{d['decision_id']} (line {d['line_no']})"
        if not src.body_start <= i < len(src.lines):
            fail(f"{ident}: line outside the body")
        if d["action"] not in ISSUE_KIND:
            fail(f"{ident}: unknown action '{d['action']}'")
        n = src.lines[i].count(d["anchor_ar"])
        if n != 1:
            fail(f"{ident}: anchor found {n} times, expected exactly once")
        d["col"] = src.lines[i].index(d["anchor_ar"])
        d["offset"] = src.off[i] + d["col"]
        d["end_i"] = int(d["end_line"]) - 1 if d["end_line"] else i
        d["used"] = False
        by_line.setdefault(i, []).append(d)
    for ds in by_line.values():
        ds.sort(key=lambda d: d["col"])
    return by_line


def blank_item_numbers(src, ev, decisions):
    """Blank printed numbers of item headings so they are neither words nor heading text."""
    for e in ev:
        i = e["i"]
        ds = [d for d in decisions.get(i, []) if d["action"] == "item"]
        if e["kind"] == "numbered" and e["role"] == "item_start":
            src.blank(src.off[i], src.off[i] + RE_TAG_NUMBERED.match(e["line"]).end())
        for d in ds:
            if not e["line"].startswith("### "):
                src.blank(d["offset"], d["offset"] + RE_DECIDED_NUMBER.match(
                    src.text, d["offset"]).end() - d["offset"])
            elif d["number_suffix"]:
                # the suffix letter opens the line after an empty tagged heading
                m = re.compile(rf"# {d['number_suffix']}\s+").match(src.text, src.off[i + 1])
                if m:
                    src.blank(m.start(), m.end())


class Builder:
    """Walk the body once and cut it into items, references and text blocks."""

    def __init__(self, src, ev, decisions):
        self.src, self.ev, self.decisions = src, ev, decisions
        self.items, self.refs, self.blocks, self.issues = [], [], [], []
        self.headings = ["", "", ""]
        self.last_heading = ""
        self.level1 = []  # heading texts
        self.dict_start = self.khatima_start = None
        self.cur = None  # open item
        self.ref = None  # open reference
        self.ref_end = 0  # first line index after the open reference's tagged extent
        self.run = None  # start offset of unowned text

    # -- helpers
    def section_of(self, i):
        if self.dict_start is None or i < self.dict_start:
            return "introduction"
        if self.khatima_start is None or i < self.khatima_start:
            return "dictionary"
        return "other"

    def letter(self, i):
        l1 = self.headings[0]
        if l1.startswith("حرف"):
            return l1
        return "حرف الألف" if self.section_of(i) == "dictionary" else ""

    def block_kind(self, i):
        if self.khatima_start is not None and i >= self.khatima_start:
            return "khatima"
        return {1: "preface", 2: "teacher_list", 3: "muqaddima"}.get(len(self.level1),
                                                                     "section_text")

    def issue(self, kind, a, b, action, needs_review=True, item=None, detail="", e=None):
        i = self.src.line_of(a) - 1
        k = i - self.src.body_start
        ctx = " ".join(strip_markup(x["line"], keep_number=True) for x in self.ev[k:k + 3])
        if a != self.src.off[i]:
            ctx = strip_markup(self.src.text[a:a + 400].replace("\n", " "))
        self.issues.append({
            "issue": kind, "line_no": i + 1, "char_start": a, "char_end": b,
            "item_ref": item, "printed_series": (e or {}).get("series", ""),
            "printed_number": (e or {}).get("number", ""),
            "context_ar": display(ctx)[:160], "action_taken": action,
            "needs_review": needs_review, "detail": detail})

    def line_end(self, i):
        return self.src.off[i] + len(self.src.lines[i])

    # -- closing units
    def close_run(self, end):
        if self.run is None:
            return
        a, self.run = self.run, None
        if not self.src.plain[a:end].strip():
            return  # only markup: nothing to own
        i = self.src.line_of(a) - 1
        self.blocks.append({"block_kind": self.block_kind(i), "heading_ar": self.last_heading,
                            "word_count": word_count(self.src.words[a:end]),
                            "_dict": self.section_of(i) == "dictionary",
                            **self.src.extent(a, end)})

    def close_ref(self, end):
        if self.ref is None:
            return
        self.ref["_end"] = min(end, self.ref["_end"])
        self.ref = None

    def close_all(self, end):
        self.close_ref(end)
        self.close_run(end)
        if self.cur is not None:
            self.cur["_end"] = end
            self.cur = None

    def cut_by_decision(self):
        if self.cur is not None:
            self.cur["_touched"] = True

    # -- opening units
    def open_item(self, i, start, series, number, corrected="", suffix="", kind="entry"):
        self.close_all(start)
        self.cur = {
            "item_id": f"I{len(self.items) + 1:04d}", "_start": start, "item_kind": kind,
            "section": self.section_of(i),
            "heading_group_ar": " > ".join(x for x in self.headings if x),
            "_letter": self.letter(i), "printed_series": series,
            "printed_number_raw": number, "printed_number_corrected": corrected,
            "number_suffix": suffix, "_issues": [], "_touched": False}
        self.items.append(self.cur)

    def open_ref(self, k, start, end_k, decided):
        self.close_all(start)
        src, ev = self.src, self.ev
        end = self.line_end(ev[end_k - 1]["i"])
        parts = src.text[start:end].split("\n")
        t = " ".join(strip_markup(p) for p in parts)
        self.ref = {"ref_id": f"R{len(self.refs) + 1:04d}", "_start": start, "_end": end,
                    "_text": t, "_after": self.items[-1]["item_id"] if self.items else "",
                    "_decided": decided, "line_no": ev[k]["i"] + 1}
        self.refs.append(self.ref)
        self.ref_end = end_k

    # -- decisions
    def apply(self, d, k):
        e = self.ev[k]
        i = e["i"]
        start = d["offset"]
        action, ident = d["action"], d["decision_id"]
        end = self.line_end(d["end_i"])
        kind, taken = ISSUE_KIND[action], f"decision {ident}"
        # a decision may only confirm what the rules already say about this line
        confirms = (d["col"] == 0 and action in ("continuation", "reference")
                    and e.get("role") == action)
        if confirms:
            kind = e["why"] if action == "continuation" else "reference_confirmed"
            taken = f"confirmed by {taken}"
        if action == "not_heading":  # ordinary text; nothing changes in the walk
            item = self.cur["item_id"] if self.cur else ""
        elif action == "item":
            self.cut_by_decision()
            raw, fixed = d["printed_number_raw"], d["printed_number_corrected"]
            self.open_item(i, start, d["series"], int(raw) if raw.isdigit() else raw,
                           int(fixed) if fixed else "", d["number_suffix"])
            self.cur["_touched"] = True
            item = self.cur["item_id"]
            end = self.line_end(i)
        elif action == "reference":
            if not confirms:  # a confirmed reference cuts nothing
                self.cut_by_decision()
            end_k = reference_extent(self.ev, k)
            self.open_ref(k, start, end_k, True)
            item = self.ref["_after"]
            end = self.ref["_end"]
        elif action == "continuation":
            if self.cur is None:
                fail(f"{ident}: continuation, but no item is open at line {i + 1}")
            if confirms:
                self.cur["_issues"].append(e["why"])
            else:
                self.cur["_touched"] = True
            item = self.cur["item_id"]
        elif action == "reference_continuation":
            last = self.refs[-1] if self.refs else None
            between = self.src.plain[last["_end"]:start] if last else "x"
            if last is None or between.strip() or self.cur is not None:
                fail(f"{ident}: reference_continuation does not follow a reference")
            self.run = None
            self.ref = last
            last["_end"] = end
            self.ref_end = d["end_i"] - self.src.body_start + 1
            last["_decided"] = True
            last["_text"] += " " + " ".join(strip_markup(x) for x in
                                            self.src.text[start:end].split("\n"))
            item = last["_after"]
        else:  # section_text
            self.cut_by_decision()
            item = self.items[-1]["item_id"] if self.items else ""
            self.close_all(start)
            self.run = start
        d["used"] = True
        self.issue(kind, start, end, taken, needs_review=False,
                   item=item, detail=f"lines {i + 1}-{self.src.line_of(end - 1)}", e=e)

    # -- the walk
    def heading(self, e):
        self.close_all(self.src.off[e["i"]])
        if e["kind"] == "unknown_heading":
            self.issue("unknown_heading", self.src.off[e["i"]], self.line_end(e["i"]),
                       "treated as a boundary", e=e)
            return
        level, t = e["level"], e["text"]
        self.last_heading = t
        self.headings[level - 1:] = [t] + [""] * (3 - level)
        if level == 1:
            self.level1.append(t)
            if t.startswith("[خاتمة]"):
                self.khatima_start = e["i"]
        elif level == 2:
            if self.dict_start is None and re.match(r"من [اأ]سمه", t):
                self.dict_start = e["i"]
            if t.startswith("كتب الأوائل") and len(self.level1) != 4:
                fail("expected «كتب الأوائل» under the fourth level-1 heading")

    def tagged_line(self, k):
        """A line that carries no decision at its first column."""
        e = self.ev[k]
        i, role = e["i"], e["role"]
        start = self.src.off[i]
        if role == "item_start":
            kind = "hafiz_list" if e["kind"] == "hafiz" else "entry"
            self.open_item(i, start, e.get("series", "none"), e.get("number", ""), kind=kind)
            if e["kind"] == "numbered" and e["tag"] == "$$":
                self.issue("tag_variant", start, self.line_end(i), "read as person-series heading",
                           needs_review=False, item=self.cur["item_id"],
                           detail="tag '### $$' instead of '### $'", e=e)
                self.cur["_issues"].append("tag_variant")
        elif role == "reference":
            self.open_ref(k, start, reference_extent(self.ev, k), False)
            if ROUTE_CUE.search(self.ref["_text"]):
                self.issue("reference_with_content", start, self.line_end(i),
                           "kept as reference; contains a transmission cue, may be an untagged item",
                           item=self.ref["_after"], e=e)
        elif role == "continuation" and self.cur is not None:
            self.issue(e["why"], start, self.line_end(i),
                       "treated as continuation of the preceding item",
                       needs_review=e["why"] != "mis_tagged_continuation",
                       item=self.cur["item_id"], e=e)
            self.cur["_issues"].append(e["why"])
        elif self.cur is None and self.ref is None:
            if role == "continuation":
                self.issue("possible_untagged_item", start, self.line_end(i),
                           "not a reference and no open item; left outside any item",
                           detail="'### $$$' text after a reference; may be an untagged item", e=e)
            if self.run is None and e["kind"] != "blank":
                self.run = start

    def check_split_rule(self, k, ds):
        e = self.ev[k]
        if e["kind"] != "ref" or e.get("why") == "mis_tagged_continuation":
            return
        first = next((d for d in ds if d["col"] == 0), None)
        if first:
            final = first["action"]
        else:
            final = e["role"]
        rule = split_rule(self.ev, k)
        decided = bool(self.decisions.get(e["i"]))
        if rule != (final == "continuation"):
            start = self.src.off[e["i"]]
            self.issue("split_rule_disagrees", start, self.line_end(e["i"]),
                       "none; role kept as decided by the other rules",
                       needs_review=not decided, item=self.items[-1]["item_id"] if self.items else "", e=e,
                       detail=f"split-sentence rule says {'split' if rule else 'not split'}; "
                              f"final role: {final}"
                              + (f" ({first['decision_id']})" if first else ""))

    def build(self):
        for k, e in enumerate(self.ev):
            i = e["i"]
            ds = self.decisions.get(i, [])
            cuts = [d for d in ds if d["action"] != "not_heading"]  # those that affect the walk
            if self.ref is not None and k >= self.ref_end:
                self.close_ref(self.ref["_end"])
            if e["kind"] in ("section", "unknown_heading"):
                if ds:
                    fail(f"{ds[0]['decision_id']}: decision on a section heading")
                self.heading(e)
                continue
            if not (cuts and cuts[0]["col"] == 0):
                if cuts:  # the text before a mid-line anchor is ordinary continuation text
                    if self.cur is None and self.ref is None and self.run is None:
                        self.run = self.src.off[i]
                elif self.ref is None or e["role"] != "content":
                    self.tagged_line(k)
            self.check_split_rule(k, cuts)
            for d in ds:
                self.apply(d, k)
        self.close_all(len(self.src.text))
        unused = [d["decision_id"] for v in self.decisions.values() for d in v if not d["used"]]
        if unused:
            fail("decisions not used: " + " ".join(unused))


# --- item and reference columns -----------------------------------------------
def finish_items(src, items):
    for it in items:
        a, b = it["_start"], it["_end"]
        it.update(src.extent(a, b))
        body = src.words[a:it["char_end"]]
        it["_clean"] = re.sub(r"\s+", " ", src.plain[a:it["char_end"]]).strip()
        it["word_count_total"] = word_count(body)
        head_src = src.clean(a, it["char_end"])[:300]
        note = ""
        if it["item_kind"] == "hafiz_list":
            it["heading_ar"] = it["heading_group_ar"].split(" > ")[-1]
        else:
            c = head_src.find(":")
            if 0 < c <= 120:
                it["heading_ar"] = head_src[:c].strip()
            else:
                it["heading_ar"] = " ".join(head_src.split()[:8])
                note = "heading_no_colon: first 8 words used"
        it["heading_translit"] = ""
        it["notes"] = note
        corrected = {"mis_tagged_continuation", "split_midline", "false_heading_year"}
        it["boundary_status"] = ("corrected" if it["_touched"] or corrected & set(it["_issues"])
                                 else "auto")


def numbering(items):
    """number_issue per item and the rows of numbering_issues.csv."""
    num_issues = []
    for it in items:
        it["number_issue"] = "none"

    def add(series, n, kind, it, detail):
        num_issues.append({"series": series, "printed_number": n, "issue": kind,
                           "item_id": it["item_id"] if it else "",
                           "line_no": it["line_start"] if it else "", "detail": detail})

    for series in ("person", "book"):
        # sub-entries (with a suffix) are outside the duplicate/gap logic
        seq = [it for it in items if it["printed_series"] == series and not it["number_suffix"]]
        number = lambda it: it["printed_number_corrected"] or it["printed_number_raw"]
        seen, prev = {}, 0
        for idx, it in enumerate(seq):
            n = number(it)
            if it["printed_number_corrected"]:  # correction from the decision file
                it["number_issue"] = "misprint"
                add(series, it["printed_number_raw"], "misprint", it, f"read as {n} (decision)")
            if n in seen:
                it["number_issue"] = "duplicate"
                add(series, n, "duplicate", it, f"also {seen[n]}")
            elif n > prev + 1 and idx + 1 < len(seq) and number(seq[idx + 1]) == prev + 2:
                it["number_issue"] = "misprint"
                it["printed_number_corrected"] = prev + 1
                add(series, n, "misprint", it, f"read as {prev + 1} (between {prev} and {prev + 2})")
                seen.setdefault(prev + 1, it["item_id"])
                prev += 1
                continue
            elif n > prev + 1:
                it["number_issue"] = "gap_before"
                missing = list(range(prev + 1, n))
                lab = str(missing[0]) if len(missing) == 1 else f"{missing[0]}-{missing[-1]}"
                before = seq[idx - 1]["item_id"] if idx else "start"
                add(series, n, "gap_before", it, f"missing {lab} (after {before})")
            elif n < prev:
                it["number_issue"] = "other"
                add(series, n, "out_of_order", it, f"follows {prev}")
            seen.setdefault(n, it["item_id"])
            prev = max(prev, n)
        add(series, prev, "summary", None,
            f"{len(seq)} numbered entries; highest number {prev}; {len(seen)} distinct numbers")
    return num_issues


def untagged_headings(src, b, num_issues, decided_lines):
    """Report «NAME (n):» lines inside dictionary items and link them to numbering gaps."""
    items = b.items
    for it in items:
        if it["section"] != "dictionary" or it["item_kind"] != "entry":
            continue
        for j in range(it["line_start"] + 1, it["line_end"]):
            m = UNTAGGED_HEAD.match(src.lines[j])
            if j in decided_lines or not m or re.match(r"(و|ف|قال|قلت|فائدة|تنبيه|تتمة|ونص)", m.group(1)) \
                    or '"' in m.group(1):
                continue
            b.issue("possible_untagged_heading", src.off[j], b.line_end(j),
                    "none; candidate for a missing item heading", item=it["item_id"])
    cand = {}
    for iss in b.issues:
        if iss["issue"] == "possible_untagged_heading":
            cand.setdefault(iss["item_ref"], []).append(str(iss["line_no"]))
    index = {it["item_id"]: n for n, it in enumerate(items)}
    for ni in num_issues:
        if ni["issue"] != "gap_before":
            continue
        back_items = []
        for back in range(index[ni["item_id"]] - 1, -1, -1):
            back_items.append(items[back])
            if items[back]["printed_series"] == ni["series"]:
                break
        hits = [h for it in back_items for h in cand.get(it["item_id"], [])]
        m = re.search(r"missing (\d+)(?:-(\d+))?", ni["detail"])
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        if hi - lo < 5:
            for miss in range(lo, hi + 1):
                rx = re.compile(rf"(?<![\d.]){miss}\s*-\s+\S")
                hits += [f"{j + 1}(number {miss} inline)" for it in back_items
                         for j in range(it["line_start"] - 1, it["line_end"])
                         if rx.search(src.lines[j])]
        ni["candidate_lines"] = " ".join(dict.fromkeys(hits))


HINT_RE = re.compile(r"\(([^()]*?(?:انظر|سبق|تقدم)[^()]*)\)")


def match_reference(head, full, hint, by_letter):
    """Automatic target resolution: (target_item_id, status, method note)."""
    target, status, how = "", "unresolved", ""
    if not hint:
        return target, status, how
    letter = ""
    lm = re.search(r"حرف\s+(ال\S+)", hint)
    if lm:
        letter = "حرف " + lm.group(1)
    name = re.sub(r"حرف\s+\S+|(?<!\S)ص\s*\d+", " ", hint)
    name = re.sub(r"(?<!\S)(انظر|وانظر|فانظر|ترجمته|ترجمة|سبق|تقدم|ذكره|في|من|أيضا|ايضا"
                  r"|هناك|منه|له|أولا|اولا|إثر|اثر)(?!\S)", " ", name)
    name = norm(re.sub(r"[^\w\s]", " ", name))
    pool = by_letter.get(letter, []) if letter else [it for v in by_letter.values() for it in v]
    cands = []
    if len(name) >= 3:
        cands = [it for it in pool if norm(it["heading_ar"]).startswith(name)
                 or (len(norm(it["heading_ar"])) >= 3 and name.startswith(norm(it["heading_ar"])))]
        how = "hint name vs. item heading" + (" within letter" if letter else "")
    elif letter:
        # name forms: the reference heading, then the name before the hint in its text
        before_hint = re.sub(r"^(هو|لشيخنا|للشيخ|لل|ل)\s*", "", full.split("(")[0].strip())
        for text, label in ((head, "heading"), (before_hint, "text")):
            toks = [x for x in norm(re.sub(r"[^\w\s]", " ", text)).split()
                    if x not in ("بن", "بنت", "هو", "شيخنا")]
            for width in (3, 2, 1):
                if len(toks) < width:
                    continue
                key = " ".join(toks[-width:])
                if len(key) < 4 or key in ("ابن", "ابو", "ابي"):
                    continue
                found = [it for it in pool if re.search(rf"(?<!\S){re.escape(key)}(?!\S)",
                                                        norm(it["heading_ar"]))]
                exact = [it for it in found if norm(it["heading_ar"]).endswith(key)]
                if len(exact) == 1:
                    found = exact
                if found:
                    cands = found
                    how = f"{label} tail '{key}' within letter"
                    break
            if len(cands) == 1:
                break
    cands = list({id(c): c for c in cands}.values())
    if len(cands) == 1:
        target, status = cands[0]["item_id"], "resolved"
    elif len(cands) > 1:
        status = "ambiguous"
        how += f"; {len(cands)} candidates: " + " ".join(c["item_id"] for c in cands[:6])
    return target, status, how


def finish_references(src, refs, items):
    by_letter = {}
    for it in items:
        if it["section"] == "dictionary":
            by_letter.setdefault(it["_letter"], []).append(it)
    for r in refs:
        t = display(r["_text"])
        c = t.find(":")
        head, full = (t[:c].strip(), t[c + 1:].strip()) if c > 0 else (t, "")
        x = src.extent(r["_start"], r["_end"])
        hm = HINT_RE.search(t)
        hint = hm.group(1).strip() if hm else ""
        target, status, how = match_reference(head, full, hint, by_letter)
        r.update({
            "heading_ar": head, "full_text_ar": full, "after_item_id": r["_after"],
            "vol": x["vol_start"], "page": x["page_start"], "char_start": x["char_start"],
            "char_end": x["char_end"], "target_hint_ar": hint, "target_item_id": target,
            "auto_target_item_id": target,
            "target_person_id": "", "resolution_status": status, "name_form_type": "",
            "resolution_note": how, "target_method": "auto",
            "ref_kind": "reference_with_content" if ROUTE_CUE.search(r["_text"]) else "reference"})


def apply_reference_targets(refs, items):
    """Manual targets override the automatic matching."""
    if not REF_TARGETS.exists():
        return 0
    item_at = {it["line_start"]: it["item_id"] for it in items}
    ref_at = {r["line_no"]: r for r in refs}
    rows = read_csv(REF_TARGETS)
    seen = set()
    for row in rows:
        line = int(row["ref_line_no"])
        if line in seen:
            fail(f"reference_targets: line {line} is listed twice")
        seen.add(line)
        if line not in ref_at:
            fail(f"reference_targets: line {line} is not a reference")
        if row["status"] not in ("resolved", "multiple", "ambiguous", "no_item",
                                 "unresolved"):
            fail(f"reference_targets: line {line}: unknown status '{row['status']}'")
        targets = [int(x) for x in row["target_line_nos"].split(";") if x.strip()]
        for t in targets:
            if t not in item_at:
                fail(f"reference_targets: line {line}: no item starts on target line {t}")
        ref_at[line].update(target_item_id=";".join(item_at[t] for t in targets),
                            resolution_status=row["status"], resolution_note=row["note_ja"],
                            target_method="decision")
    return len(rows)


def compare_auto_targets(refs):
    """How the automatic matching fares against the decided targets."""
    counts = dict.fromkeys(("decided", "equal", "wrong", "partial", "missing"), 0)
    for r in refs:
        if r["target_method"] != "decision":
            continue
        auto = r["auto_target_item_id"]
        decided = set(r["target_item_id"].split(";")) - {""}
        if not auto:
            key = "missing" if decided else "equal"
        elif auto not in decided:
            key = "wrong"
        else:
            key = "equal" if len(decided) == 1 else "partial"
        counts["decided"] += 1
        counts[key] += 1
    return counts


# --- teacher list --------------------------------------------------------------
def build_teachers(src, ev):
    """Entries of al-Kattani's teacher list (second level-1 section)."""
    teachers, level1, group, cur = [], 0, "", None
    for e in ev:
        if e["kind"] == "section":
            level1 += e["level"] == 1
            group = e["text"] if e["level"] == 2 else ""
            cur = None
        elif level1 == 2 and group:
            ln, i = e["line"], e["i"]
            if ln.startswith("# "):
                cur = {"letter_group_ar": group, "_a": src.off[i] + 2, "line_no": i + 1}
                cur["_b"] = src.off[i] + len(ln)
                teachers.append(cur)
            elif ln.startswith("~~") and cur:
                cur["_b"] = src.off[i] + len(ln)
    expected = 1
    for n, t in enumerate(teachers, 1):
        a = t["_a"]
        b = a + len(RE_TRAILING_MARKUP.sub("", src.text[a:t["_b"]]))
        name = re.sub(r"\s+", " ", src.plain[a:b]).strip()
        m = RE_TEACHER_NUMBER.match(name)
        num = int(m.group(1)) if m else None
        suffix = m.group(2).strip() if m else ""
        issue = "none"
        if m is None:
            issue = "missing_number"
            expected += 1
        elif not suffix:
            if num != expected:
                issue = "other"
            expected = num + 1
        vol, page = src.page_at(a)
        t.update({"teacher_id": f"K{n:03d}", "printed_number_raw": num if m else "",
                  "number_suffix": suffix, "name_ar": name[m.end():] if m else name,
                  "number_issue": issue, "vol": vol, "page": page, "char_start": a,
                  "char_end": b, "notes": "continues on a second line" if "\n" in src.text[a:b]
                  else ""})
    return teachers


# --- date expressions (codebook §10.1) ------------------------------------------
YR = r"(?:سنة|عام)"
NOT_DECIMAL = r"(?!\d|[.,٫]\d)"
AR_WORD = "ء-ْ"
# year in words after the article: decade, hundred(s) or thousand, or a unit leading to one
W_DEC = r"(?:عشرين|ثلاثين|[أا]ربعين|خمسين|ستين|سبعين|ثمانين|تسعين)"
W_HUND = (r"(?:(?:ثلاث|[أا]ربع|خمس|ست|سبع|ثمان|ثماني|تسع)\s?)?"
          r"(?:مائة|مئة|مائتين|مئتين|[أا]لف)")
W_UNIT = (r"(?:[إا]حدى|[إا]حد|اثنين|اثنتين|ثلاثة|ثلاث|[أا]ربعة|[أا]ربع|خمسة|خمس|ستة|ست"
          r"|سبعة|سبع|ثمانية|ثمان|تسعة|تسع|عشرة|عشر)")
W_MORE = rf"\s+(?:عشرة?\s+)?و(?:ال)?(?:{W_DEC}|{W_HUND})"
YEAR_IN_WORDS = (rf"ال(?:{W_DEC}|{W_HUND}|{W_UNIT}(?={W_MORE}))(?:{W_MORE})*"
                 rf"(?![{AR_WORD}])")
DATE_PATTERNS = [
    ("E01", "digit year", "exact", YR + r"\s*\d{3,4}" + NOT_DECIMAL),
    ("E02", "abbreviated digit year (1-2 digits)", "exact; reconstructed", YR + r"\s*\d{1,2}(?![\d.,٫])"),
    ("E03", "dot inside digit year (e.g. 1.87 = 1087; '.' for Arabic zero)", "exact; reconstructed (typo)", YR + r"\s*\d+[.,٫]\d+"),
    ("E03b", "3-digit year from 1 + trailing dot (e.g. 132. = 1320?; ambiguous with full stop)", "check: '.' for zero or full stop", YR + r"\s*1\d{2}\.(?!\d)"),
    ("E04", "year in words", "exact (as words)", YR + r"\s+(?:[إا]حدى|[إا]حد|اثن|ثنت|ثلاث|[أا]ربع|خمس|ست|سبع|ثمان|تسع|عشر|مائ|ألف)"),
    ("E05", "digits attached to a word (e.g. توفي752, سنة1276)", "spacing artefact", r"[ء-ي](?:\d{3,4})"),
    ("E06", "نيف after a year cue", "nayyif", YR + rf"[^.،]{{0,25}}?(?<![{AR_WORD}])و?ني\u0651?[\u064b-\u0650\u0652]*ف"
     rf"(?:[\u064b-\u0652]*ا)?[\u064b-\u0652]*(?![{AR_WORD}])"),
    ("E07", "نيف as a word", "nayyif (incl. non-date)",
     rf"(?<![{AR_WORD}])[وفبل]?ني\u0651?[\u064b-\u0650\u0652]*ف(?:[\u064b-\u0652]*ا)?[\u064b-\u0652]*(?![{AR_WORD}])"),
    ("E08", "after + year", "after", r"بعد\s+" + YR),
    ("E08b", "after + bare digit year", "after", rf"(?<![{AR_WORD}])[وف]?بعد\s+\d{{3,4}}" + NOT_DECIMAL),
    ("E08c", "after + year in words (candidates)", "after",
     rf"(?<![{AR_WORD}])[وف]?بعد\s+" + YEAR_IN_WORDS),
    ("E09", "before + year", "before", r"قبل\s+" + YR),
    ("E09b", "before + bare digit year", "before", rf"(?<![{AR_WORD}])[وف]?قبل\s+\d{{3,4}}" + NOT_DECIMAL),
    ("E09c", "before + year in words (candidates)", "before",
     rf"(?<![{AR_WORD}])[وف]?قبل\s+" + YEAR_IN_WORDS),
    ("E10", "circa + year", "circa", r"(?:في\s+حدود|حدود|نحو|قرابة|حوالي|حوالى)\s+" + YR),
    ("E11", "floruit (حيا سنة)", "floruit", r"(?<!\S)حيا\s+(?:" + YR + r"|في)"),
    ("E12", "early/mid/late century", "century_early/mid/late", r"(?:أوائل|أواسط|أواخر|أول|وسط|آخر|صدر|منتصف)\s+(?:القرن|المائة)"),
    ("E13", "century mention", "century", r"(?:القرن|المائة)\s+ال\S+"),
    ("E14", "death cue + year", "event = death", r"(?:المتوفى|المتوفي|توفي|توفى|مات|وفاته|وفاة)\D{0,30}?" + YR + r"\s*\S"),
    ("E15", "birth cue + year", "event = birth", r"(?:ولد|مولده)\D{0,30}?" + YR + r"\s*\S"),
    ("E16", "variant (وقيل + year)", "variant_group", r"وقيل\s+(?:\S+\s+)?" + YR),
    ("E17", "Arabic-Indic digits", "digit form", r"[٠-٩]+"),
]


def date_counts(src, items):
    body_text = " ".join(strip_markup(ln, keep_number=True) for ln in src.lines[src.body_start:])
    body_text = re.sub(r"\s+", " ", body_text)
    rows = []
    for pid, label, qual, pat in DATE_PATTERNS:
        rx = re.compile(pat)
        n_occ, n_items, examples = 0, 0, []
        for it in items:
            ms = list(rx.finditer(it["_clean"]))
            if ms:
                n_items += 1
                n_occ += len(ms)
                if len(examples) < 3:
                    m = ms[0]
                    examples.append(f"{it['item_id']}: …{it['_clean'][max(0, m.start() - 25):m.end() + 15]}…")
        rows.append({"expr_id": pid, "label": label, "codebook_mapping": qual, "regex": pat,
                     "n_occurrences_in_items": n_occ, "n_items": n_items,
                     "n_occurrences_full_text": len(rx.findall(body_text)),
                     "examples": " | ".join(examples)})
    return rows


def accounting(src, items, refs, blocks):
    """Every non-heading, non-markup body character belongs to exactly one unit."""
    spans = sorted((u["char_start"], u["char_end"]) for u in [*items, *refs, *blocks])
    for (_, b1), (a2, _) in zip(spans, spans[1:]):
        if a2 < b1:
            fail(f"accounting: overlapping units at offset {a2} (line {src.line_of(a2)})")
    free = list(src.plain)
    for a, b in spans:
        free[a:b] = " " * (b - a)
    free = "".join(free)
    heading_words, body_words = 0, 0
    for i in range(src.body_start, len(src.lines)):
        a, ln = src.off[i], src.lines[i]
        if RE_SECTION.match(ln):
            heading_words += word_count(src.words[a:a + len(ln)])
            if any(s < a + len(ln) and e > a for s, e in spans):
                fail(f"accounting: a unit covers the section heading on line {i + 1}")
            continue
        body_words += word_count(src.words[a:a + len(ln)])
        if free[a:a + len(ln)].strip():
            fail(f"accounting: text on line {i + 1} belongs to no unit")
    n_items = sum(it["word_count_total"] for it in items)
    n_refs = sum(word_count(src.words[r["char_start"]:r["char_end"]]) for r in refs)
    n_blocks = sum(b["word_count"] for b in blocks)
    if n_items + n_refs + n_blocks != body_words:
        fail(f"accounting: {n_items}+{n_refs}+{n_blocks} != {body_words} words")
    outside = [b for b in blocks if b["_dict"]]
    return {"body_words_excluding_section_headings": body_words,
            "section_heading_words_counted_separately": heading_words,
            "item_words": n_items, "reference_words": n_refs, "text_block_words": n_blocks,
            "text_blocks_by_kind": Counter(b["block_kind"] for b in blocks),
            "text_block_words_by_kind": {k: sum(b["word_count"] for b in blocks
                                                if b["block_kind"] == k)
                                         for k in dict.fromkeys(b["block_kind"] for b in blocks)},
            "dictionary_text_outside_items": {"blocks": len(outside),
                                              "words": sum(b["word_count"] for b in outside)}}


def id_changes(items):
    """Map v0.1 item ids to the new ones by the offset of the heading."""
    old = {int(r["char_start"]): r["item_id"] for r in read_csv(ITEMS_V01)}
    lost = set(old) - {it["char_start"] for it in items}
    if lost:
        fail(f"v0.1 items with no counterpart at offsets {sorted(lost)}")
    rows = []
    for it in items:
        was = old.get(it["char_start"], "")
        rows.append({"old_item_id": was, "new_item_id": it["item_id"],
                     "char_start": it["char_start"],
                     "change": "new" if not was else "same" if was == it["item_id"]
                     else "renumbered"})
    return rows


ITEM_FIELDS = ["item_id", "item_kind", "section", "heading_group_ar", "printed_series",
               "printed_number_raw", "printed_number_corrected", "number_suffix", "number_issue",
               "heading_ar", "heading_translit", "vol_start", "page_start", "vol_end",
               "page_end", "char_start", "char_end", "word_count_total",
               "word_count_bio", "word_count_assessment", "word_count_route",
               "word_count_other", "boundary_status", "notes", "line_start", "line_end"]
REF_FIELDS = ["ref_id", "heading_ar", "full_text_ar", "after_item_id", "vol", "page",
              "char_start", "char_end", "target_hint_ar", "target_item_id",
              "target_person_id", "resolution_status", "name_form_type",
              "resolution_note", "line_no", "ref_kind", "target_method", "auto_target_item_id"]
BLOCK_FIELDS = ["block_id", "block_kind", "heading_ar", "vol_start", "page_start", "vol_end",
                "page_end", "char_start", "char_end", "line_start", "line_end", "word_count"]
TEACHER_FIELDS = ["teacher_id", "printed_number_raw", "number_suffix", "letter_group_ar",
                  "name_ar", "number_issue", "vol", "page", "char_start", "char_end",
                  "line_no", "notes"]


def main():
    src = Source()
    ev = classify_lines(src)
    assign_roles(ev)
    decisions = load_decisions(src)
    blank_item_numbers(src, ev, decisions)
    src.freeze()

    b = Builder(src, ev, decisions)
    b.build()
    items, refs, blocks, issues = b.items, b.refs, b.blocks, b.issues
    finish_items(src, items)
    num_issues = numbering(items)
    untagged_headings(src, b, num_issues, set(decisions))
    finish_references(src, refs, items)
    n_targets = apply_reference_targets(refs, items)
    for n, blk in enumerate(blocks, 1):
        blk["block_id"] = f"X{n:04d}"
    teachers = build_teachers(src, ev)
    acc = accounting(src, items, refs, blocks)

    issues.sort(key=lambda r: (r["line_no"], r["char_start"]))
    for n, iss in enumerate(issues, 1):
        iss["issue_id"] = f"B{n:04d}"

    OUT_PROCESSED.mkdir(parents=True, exist_ok=True)
    OUT_STAGE1.mkdir(parents=True, exist_ok=True)
    write_csv(OUT_PROCESSED / "items.csv", items, ITEM_FIELDS)
    write_csv(OUT_PROCESSED / "references.csv", refs, REF_FIELDS)
    write_csv(OUT_PROCESSED / "text_blocks.csv", blocks, BLOCK_FIELDS)
    write_csv(OUT_PROCESSED / "teachers.csv", teachers, TEACHER_FIELDS)
    write_csv(OUT_STAGE1 / "item_id_changes.csv", id_changes(items),
              ["old_item_id", "new_item_id", "char_start", "change"])
    write_csv(OUT_STAGE1 / "boundary_issues.csv", issues,
              ["issue_id", "issue", "item_ref", "line_no", "char_start", "char_end",
               "printed_series", "printed_number", "context_ar", "action_taken",
               "needs_review", "detail"])
    write_csv(OUT_STAGE1 / "numbering_issues.csv", num_issues,
              ["series", "printed_number", "issue", "item_id", "line_no", "detail",
               "candidate_lines"])
    write_csv(OUT_STAGE1 / "date_expression_counts.csv", date_counts(src, items),
              ["expr_id", "label", "codebook_mapping", "n_occurrences_in_items", "n_items",
               "n_occurrences_full_text", "regex", "examples"])

    summary = {
        "codebook_version": CODEBOOK_VERSION,
        "raw_file": RAW.name,
        "raw_sha256": hashlib.sha256(src.raw_bytes).hexdigest(),
        "items": len(items),
        "items_by_kind_series_section": Counter(
            f"{it['item_kind']}|{it['printed_series']}|{it['section']}" for it in items),
        "items_boundary_corrected": sum(it["boundary_status"] == "corrected" for it in items),
        "references": len(refs),
        "references_by_status": Counter(r["resolution_status"] for r in refs),
        "reference_target_decisions": n_targets,
        "reference_auto_vs_decided": compare_auto_targets(refs),
        "teachers": len(teachers),
        "text_blocks": len(blocks),
        "boundary_decisions_applied": sum(len(v) for v in decisions.values()),
        "boundary_issues_by_type": Counter(i["issue"] for i in issues),
        "numbering_issues_by_type": Counter(f"{i['series']}|{i['issue']}" for i in num_issues),
        "dictionary_start_line": (b.dict_start or 0) + 1,
        "khatima_start_line": (b.khatima_start or 0) + 1,
        "word_count_total": acc["item_words"],
        "accounting": acc,
    }
    out = json.dumps(summary, ensure_ascii=False, indent=2)
    (OUT_STAGE1 / "stage1_summary.json").write_text(out, encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
