"""Compare parity_dump outputs. Prints counts only (no report text), so the summary can be shared.

    python eval/parity_compare.py OUT_DIR            # lexicare vs vendored (identity) and vs pipeline
    python eval/parity_compare.py OUT_DIR --examples N --kind missing|extra|measure_missing
                                                     # N differing items, digits and capitalised names masked
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

FIELDS = ["error", "text_sha", "title", "category", "date", "cf", "name", "birth", "labs",
          "text_findings", "dates", "findings", "measures", "ai_title"]


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open()]


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip(" .;,:")


def mask(s: str) -> str:
    s = re.sub(r"\d", "9", s)
    return re.sub(r"\b[A-ZÀ-Ý][A-ZÀ-Ý']{2,}(?:\s+[A-ZÀ-Ý][A-ZÀ-Ý']{2,})+\b", "[MAIUSCOLE]", s)


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({100 * a / b:.1f}%)" if b else "0/0"


def identity(lx: list[dict], other: list[dict], label: str) -> None:
    n = len(lx)
    print(f"\n== LexiCare vs {label}: identical output per field ==")
    full = 0
    for f in FIELDS:
        same = sum(1 for a, b in zip(lx, other) if a.get(f) == b.get(f))
        print(f"  {f:14s} {pct(same, n)}")
    full = sum(1 for a, b in zip(lx, other) if all(a.get(f) == b.get(f) for f in FIELDS))
    print(f"  ALL FIELDS     {pct(full, n)}")


def covered(sent: str, others: list[str]) -> bool:
    s = norm(sent)
    return any(s and (s in norm(o) or norm(o) in s) for o in others if norm(o))


def pipeline(lx: list[dict], pl: list[dict]) -> None:
    n = len(lx)
    print("\n== LexiCare vs cmdoc pipeline ==")
    for f in ["text_sha", "title", "category", "date", "cf", "name", "labs"]:
        same = sum(1 for a, b in zip(lx, pl) if a.get(f) == b.get(f))
        print(f"  {f:14s} {pct(same, n)}")
    cat = Counter((a.get("category"), b.get("category")) for a, b in zip(lx, pl) if a.get("category") != b.get("category"))
    if cat:
        print("  category changes:", dict(cat.most_common(10)))
    tit = Counter((a.get("title"), b.get("title")) for a, b in zip(lx, pl) if a.get("title") != b.get("title"))
    if tit:
        print("  title changes (top 10):", tit.most_common(10))
    name_changes = Counter((bool(a.get("name")), bool(b.get("name"))) for a, b in zip(lx, pl) if a.get("name") != b.get("name"))
    print("  name changes (LexiCare found, cmdoc found):", dict(name_changes))

    lx_f = [x for a in lx for x in a.get("findings", [])]
    same_docs = sum(1 for a, b in zip(lx, pl) if a.get("findings", []) == b.get("findings", []))
    miss = [(i, s) for i, (a, b) in enumerate(zip(lx, pl)) for s in a.get("findings", []) if not covered(s, b.get("findings", []))]
    extra = [(i, s) for i, (a, b) in enumerate(zip(lx, pl)) for s in b.get("findings", []) if not covered(s, a.get("findings", []))]
    pl_f = sum(len(b.get("findings", [])) for b in pl)
    print(f"\n  findings: LexiCare {len(lx_f)}, cmdoc {pl_f}; documents with the identical list {pct(same_docs, n)}")
    print(f"    LexiCare findings present in cmdoc (same sentence, or one contains the other) {pct(len(lx_f) - len(miss), len(lx_f))}")
    print(f"    LexiCare findings missing in cmdoc {len(miss)} in {len({i for i, _ in miss})} documents")
    print(f"    cmdoc findings not in LexiCare     {len(extra)} in {len({i for i, _ in extra})} documents")

    def key(m):
        return (round(m[1], 1),)
    lx_m = sum(len(a.get("measures", [])) for a in lx)
    pl_m = sum(len(b.get("measures", [])) for b in pl)
    m_miss = m_extra = m_label = 0
    for a, b in zip(lx, pl):
        A = Counter(key(m) for m in a.get("measures", []))
        B = Counter(key(m) for m in b.get("measures", []))
        m_miss += sum((A - B).values())
        m_extra += sum((B - A).values())
        LA = Counter((m[0], round(m[1], 1)) for m in a.get("measures", []))
        LB = Counter((m[0], round(m[1], 1)) for m in b.get("measures", []))
        m_label += sum((LA - LB).values()) - sum((A - B).values())
    print(f"\n  organ/lesion sizes: LexiCare {lx_m}, cmdoc {pl_m}")
    print(f"    LexiCare sizes missing in cmdoc {m_miss}; extra in cmdoc {m_extra}; same size, different label {m_label}")
    refs = Counter(r for b in pl for r in b.get("measure_refs", []))
    print(f"    cmdoc sizes judged against a reference range: {dict(refs)}")

    facts = sum(b.get("facts", 0) for b in pl)
    loc = sum(b.get("located", 0) for b in pl)
    print(f"\n  citations: facts with a location in the document {pct(loc, facts)}")
    print(f"  vitals extracted: {sum(len(b.get('vitals', [])) for b in pl)} in {sum(1 for b in pl if b.get('vitals'))} documents")
    print(f"  errors: LexiCare {sum(1 for a in lx if 'error' in a)}, cmdoc {sum(1 for b in pl if 'error' in b)}",
          Counter(b.get("error") for b in pl if "error" in b))
    print(f"  AI title fallback reached: LexiCare {sum(1 for a in lx if a.get('ai_title'))} documents")
    print(f"  pages: {sum(b.get('pages', 0) for b in pl)}, OCR pages {sum(b.get('ocr_pages', 0) for b in pl)}")


def examples(lx, pl, kind: str, k: int) -> None:
    shown = 0
    for i, (a, b) in enumerate(zip(lx, pl)):
        if kind == "missing":
            items = [s for s in a.get("findings", []) if not covered(s, b.get("findings", []))]
            other = b.get("findings", [])
        elif kind == "extra":
            items = [s for s in b.get("findings", []) if not covered(s, a.get("findings", []))]
            other = a.get("findings", [])
        else:
            A = Counter(round(m[1], 1) for m in a.get("measures", []))
            B = Counter(round(m[1], 1) for m in b.get("measures", []))
            items = [str(m) for m in a.get("measures", []) if round(m[1], 1) in (A - B)]
            other = [str(m) for m in b.get("measures", [])]
        if not items:
            continue
        print(f"\n--- doc #{i} [{a.get('category')}] ---")
        for s in items:
            print("  ITEM :", mask(s)[:300])
        for s in other[:6]:
            print("  OTHER:", mask(s)[:300])
        shown += 1
        if shown >= k:
            break


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--examples", type=int, default=0)
    ap.add_argument("--kind", default="missing")
    a = ap.parse_args()
    lx, vd, pl = (load(a.out / f"{x}.jsonl") for x in ("lexicare", "vendored", "pipeline"))
    if not ([r["id"] for r in lx] == [r["id"] for r in vd] == [r["id"] for r in pl]):
        sys.exit("the three runs did not read the same documents in the same order")
    if a.examples:
        examples(lx, pl, a.kind, a.examples)
        return
    print(f"documents: {len(lx)}")
    identity(lx, vd, "cmdoc copy (same calls)")
    pipeline(lx, pl)


if __name__ == "__main__":
    main()
