#!/usr/bin/env python3
"""Independent checks of the Stage 1 outputs, reading only the raw file, the decision
file and the output tables. Prints one line per check; exit code 1 on any failure.

Usage (from the repository root):
    python -I -X utf8 scripts/check_stage1.py
"""
import csv
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data/raw/1382Kattani.FahrasFaharis.Shamela0001037-ara1.completed.mARkdown"
PROCESSED = ROOT / "data/processed"
BUILD = ROOT / "scripts/stage1_build_items.py"
OUT_DIRS = (ROOT / "data/processed", ROOT / "data/interim/stage1")
BOUNDARIES = ROOT / "data/interim/corrections/stage1_boundaries.csv"
ITEM_TAG = re.compile(r"### (\$DIC_BIB\$|\$\$\$\$|\$\$?)(?!\$)")

failed = False


def check(name, ok, detail=""):
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def rows(name):
    with open(PROCESSED / name, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def build_and_hash():
    """Run the build script and hash every file in the output directories."""
    subprocess.run([sys.executable, "-I", "-X", "utf8", str(BUILD)], check=True,
                   cwd=ROOT, stdout=subprocess.DEVNULL)
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for d in OUT_DIRS for p in sorted(d.iterdir()) if p.is_file()}


def span(r):
    return int(r["char_start"]), int(r["char_end"])


def main():
    first, second = build_and_hash(), build_and_hash()
    differ = sorted(k for k in first.keys() | second.keys() if first.get(k) != second.get(k))
    check("running the build twice gives byte-identical files", not differ, " ".join(differ))

    text = RAW.read_text(encoding="utf-8")
    items, refs = rows("items.csv"), rows("references.csv")
    blocks, teachers = rows("text_blocks.csv"), rows("teachers.csv")

    for table, key, prefix in ((items, "item_id", "I"), (refs, "ref_id", "R"),
                               (blocks, "block_id", "X"), (teachers, "teacher_id", "K")):
        ids = [r[key] for r in table]
        check(f"{key} unique and consecutive",
              ids == [f"{prefix}{n:04d}" if prefix != "K" else f"K{n:03d}"
                      for n in range(1, len(ids) + 1)])

    for name, table in (("items", items), ("references", refs), ("text_blocks", blocks),
                        ("teachers", teachers)):
        spans = [span(r) for r in table]
        check(f"{name}: char ranges in bounds, ordered, non-overlapping",
              all(0 <= a < b <= len(text) for a, b in spans)
              and all(x[1] <= y[0] for x, y in zip(spans, spans[1:])))
    spans = sorted(span(r) for r in items + refs + blocks)
    check("items, references and blocks do not overlap each other",
          all(x[1] <= y[0] for x, y in zip(spans, spans[1:])))

    # accounting: what is left over is only markup or section heading lines
    left, pos = [], text.index("#META#Header#End#") + len("#META#Header#End#")
    for a, b in spans:
        left.append(text[pos:a])
        pos = max(pos, b)
    left.append(text[pos:])
    rest = "\n".join(left)
    rest = re.sub(r"(?m)^### \|.*$", " ", rest)
    rest = re.sub(r"PageV\d+P\d+|ms\d+|(?m:^(~~|# ))", " ", rest)
    check("no body text outside items, references and blocks", not rest.strip(),
          rest.strip()[:80])

    with open(BOUNDARIES, encoding="utf-8-sig", newline="") as f:
        decisions = list(csv.DictReader(f))
    lines = text.split("\n")
    anchors = set()
    for d in decisions:
        i = int(d["line_no"]) - 1
        if d["action"] == "item":
            anchors.add(sum(len(x) + 1 for x in lines[:i]) + lines[i].index(d["anchor_ar"]))
    bad = [r["item_id"] for r in items
           if not (ITEM_TAG.match(text, span(r)[0]) or span(r)[0] in anchors)]
    check("every item starts with a heading tag or a decision anchor", not bad, " ".join(bad[:8]))
    check("every item decision starts an item", anchors <= {span(r)[0] for r in items})

    for series, top in (("person", 662), ("book", 563)):
        nums = {int(r["printed_number_corrected"] or r["printed_number_raw"]) for r in items
                if r["printed_series"] == series and not r["number_suffix"]}
        missing = sorted(set(range(1, top + 1)) - nums)
        extra = sorted(nums - set(range(1, top + 1)))
        check(f"{series} series complete 1-{top}", not missing and not extra,
              f"missing {missing[:8]} extra {extra[:8]}" if missing or extra else "")

    check("item count is 1233", len(items) == 1233, str(len(items)))
    check("reference count is 190", len(refs) == 190, str(len(refs)))
    check("teacher list has 168 entries", len(teachers) == 168, str(len(teachers)))
    nums = [int(t["printed_number_raw"]) for t in teachers
            if t["printed_number_raw"] and not t["number_suffix"]]
    check("teacher numbers are 1-167 without 4",
          nums == [n for n in range(1, 168) if n != 4])
    check("one unnumbered teacher and one suffixed entry (37)",
          sum(not t["printed_number_raw"] for t in teachers) == 1
          and [t["printed_number_raw"] for t in teachers if t["number_suffix"]] == ["37"])

    suyuti = [r for r in items if r["printed_series"] == "person"
              and "السيوطي" in r["heading_ar"] and r["printed_number_raw"] == "575"]
    words = int(suyuti[0]["word_count_total"]) if suyuti else 0
    check("al-Suyuti (person 575) has over 2,800 words", len(suyuti) == 1 and words > 2800,
          str(words))

    undecided = [r["ref_id"] for r in refs
                 if r["target_method"] != "decision" or not r["target_item_id"]]
    check("every reference has a decided target", not undecided, " ".join(undecided[:8]))
    item_ids = {r["item_id"] for r in items}
    unknown = [r["ref_id"] for r in refs for t in r["target_item_id"].split(";")
               if t and t not in item_ids]
    check("every target id exists in items.csv", not unknown, " ".join(unknown[:8]))

    with open(ROOT / "data/interim/stage1/boundary_issues.csv", encoding="utf-8", newline="") as f:
        open_issues = [r["issue_id"] for r in csv.DictReader(f) if r["needs_review"] != "false"]
    check("no boundary issue needs review", not open_issues, " ".join(open_issues[:8]))

    at = {span(r)[0]: r for r in items}
    wrong = []
    for d in decisions:
        if d["action"] != "item":
            continue
        i = int(d["line_no"]) - 1
        r = at.get(sum(len(x) + 1 for x in lines[:i]) + lines[i].index(d["anchor_ar"]), {})
        if (r.get("printed_series"), r.get("printed_number_raw"), r.get("number_suffix")) != \
                (d["series"], d["printed_number_raw"], d["number_suffix"]) or \
                (d["printed_number_corrected"]
                 and r.get("printed_number_corrected") != d["printed_number_corrected"]):
            wrong.append(d["decision_id"])
    check("items from item decisions have the expected number", not wrong, " ".join(wrong))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
