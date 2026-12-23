"""The "own exam is not a procedure" rule (verify.own_exam) on real reports, with no model.

    python -I eval/own_exam_eval.py --real /data/storage --review /review --out /out

1. Replay: the real items of the model comparison (MODEL_COMPARISON_RESULTS §3) whose section is
   "procedure". Their masked quotes are matched back to the source text; the rule is applied to the
   original quote. Shows, per label of the blinded review, how many items the rule would drop.
   This is the data the rule was designed on: a check that it does what it was built for.
2. Sweep: every line and every sentence of every exam report is offered as a "procedure" quote.
   Measures how often the report's title line is caught and which body sentences are dropped.
   The reports of the 15 comparison bundles are left out; the rest is split in two halves by a
   salted hash, "dev" (may be read to adjust the rule) and "test" (read once, at the end).

Output, outside the repository: counts in own_exam_eval.json, masked samples in samples.json.
No codice fiscale, name or file name is written; patients appear only as salted hashes in memory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

import dataclasses                                                         # noqa: E402

from cmdoc.extract import Page, extract                                    # noqa: E402
from cmdoc.summarize.verify import Verifier                                # noqa: E402
from cmdoc.understand.pseudonymize import Pseudonymizer                    # noqa: E402
from cmdoc.lexicare.report_segmenter import line_kind, sentences          # noqa: E402
from cmdoc.summarize.verify import _HEADING_KINDS, _quote_lines, own_exam, own_exam_signal  # noqa: E402
from cmdoc.understand import NARRATIVE_CATEGORIES, _metadata              # noqa: E402
from cmdoc.understand.locate import locate, normalize                     # noqa: E402
from eval.model_compare import mask                                       # noqa: E402



def _doc(path: Path):
    doc = extract(path.read_bytes(), document_id="D1")
    meta = _metadata(doc)
    return doc, meta


def sweep(path: Path) -> dict:
    """Counts for one report, plus masked texts of what the rule drops (for the sample)."""
    try:
        doc, meta = _doc(path)
    except Exception as e:                                                  # an unreadable file is a count
        return {"path": str(path), "error": type(e).__name__}
    cf = (meta.get("codice_fiscale") or "").upper()
    out = {"path": str(path), "cf": cf, "category": meta.get("report_category") or "none",
           "size": path.stat().st_size}
    if out["category"] in NARRATIVE_CATEGORIES:
        return out
    title, date = meta.get("report_type"), meta.get("report_date")
    nt = normalize(title or "")
    title_line = None
    lines_total = lines_heading_drop = lines_content_drop = 0
    dropped_content, dropped_heading = [], []
    for page in doc.pages:
        for line in page.text.split("\n"):
            q = line.strip()
            if len(q) < 3:
                continue
            lines_total += 1
            if title_line is None and nt and nt in normalize(q):
                title_line = q
            if own_exam(q, q, [line], title, date):
                if line_kind(line) in _HEADING_KINDS:
                    lines_heading_drop += 1
                    dropped_heading.append(mask(q)[:160])
                else:
                    lines_content_drop += 1
                    dropped_content.append(mask(q)[:200])
    sents = sentences(meta.get("full_text") or doc.text)
    sent_drop, dropped_sent, signals = 0, [], Counter()
    for s in sents:
        loc = locate(s, doc)
        lines = _quote_lines(s, doc.pages[loc.page_index].text, loc.line) if loc else []
        sig = own_exam_signal(s, s, lines, title, date)
        if sig:
            sent_drop += 1
            signals[sig] += 1
            dropped_sent.append(f"[{sig}] " + mask(s)[:200])
    out.update(title_found=title_line is not None,
               title_dropped=bool(title_line) and own_exam(title_line, title_line, [title_line], title, date),
               title_missed=mask(title_line)[:160] if title_line and not own_exam(title_line, title_line, [title_line],
                                                                                 title, date) else None,
               lines=lines_total, lines_heading_drop=lines_heading_drop, lines_content_drop=lines_content_drop,
               sents=len(sents), sents_drop=sent_drop, signals=dict(signals),
               dropped_sent=dropped_sent, dropped_content=dropped_content, dropped_heading=dropped_heading)
    return out


def bundles(records: list[dict], n: int, seed: int) -> list[tuple[int, list[Path]]]:
    """The same selection as model_compare.real_bundles (same order of random draws)."""
    by_cf: dict[str, list[Path]] = defaultdict(list)
    for r in sorted(records, key=lambda r: r["path"]):
        if r.get("cf"):
            by_cf[r["cf"]].append(Path(r["path"]))
    patients = sorted(cf for cf, ps in by_cf.items() if len(ps) >= 2)
    rnd = random.Random(seed)
    chosen = rnd.sample(patients, min(n, len(patients)))
    out = []
    for k, cf in enumerate(chosen, 1):
        paths = rnd.sample(by_cf[cf], min(3, len(by_cf[cf])))
        if sum(p.stat().st_size for p in paths) > 10 * 1024 * 1024:
            continue
        out.append((k, paths))
    return out


def find_original(masked_quote: str, doc) -> str | None:
    """The span of the document whose masked form is the stored masked quote."""
    target = " ".join(masked_quote.split())
    for page in doc.pages:
        lines = page.text.split("\n")
        for i in range(len(lines)):
            for j in range(i, min(i + 3, len(lines))):
                words = " ".join(lines[i:j + 1]).split()
                for a in range(len(words)):
                    for b in range(a + 1, len(words) + 1):
                        span = " ".join(words[a:b])
                        m = " ".join(mask(span).split())
                        if len(m) > len(target) + 20:
                            break
                        if m[:240] == target[:240]:
                            return span
    return None


def replay(chosen, review: Path) -> dict:
    """Every kept real item of the comparison through the full verifier, with the original quote (as the
    model saw it, pseudonymized). The items were all kept on 18 Dec, so a drop here is a new rule's."""
    items = json.loads((review / "review_items.json").read_text())
    key = json.loads((review / "review_key.json").read_text())
    labels = json.loads((review / "labels.json").read_text())
    short = {"qwen3:8b": "qwen", "medgemma2:e4b": "medgemma2", "alibayram/medgemma:latest": "medgemma_lexicare"}
    docs = {k: [_doc(p) for p in paths] for k, paths in chosen}
    table: dict = defaultdict(lambda: defaultdict(Counter))
    for it in items:
        found = None
        for doc, meta in docs.get(it["bundle"], []):
            q = find_original(it["quote"], doc)
            if q:
                found = (q, doc, meta)
                break
        outcome = "quote not matched"
        if found:
            q, doc, meta = found
            pseud = Pseudonymizer([meta.get("patient_name")])
            pdoc = dataclasses.replace(doc, pages=[Page(x.number, pseud.apply(x.text), x.ocr, x.label) for x in doc.pages])
            text = q if ("[Nome]" in it["text"] or re.search(r"9", it["text"])) else it["text"]
            v = Verifier(pseud)
            exam = (meta.get("report_category") or "none") not in NARRATIVE_CATEGORIES
            kept = v.check(it["section"], {"testo": pseud.apply(text), "citazione": pseud.apply(q), "negato": it["negated"]},
                           doc, pdoc, {}, meta.get("report_type"), meta.get("report_date"), exam_report=exam)
            outcome = "kept" if kept else "dropped: " + next(iter(v.dropped))
        for m in key[it["code"]]:
            table[short[m]][f'{it["section"]}/{labels[it["code"]]}'][outcome] += 1
    return {m: {lab: dict(c) for lab, c in sorted(t.items())} for m, t in table.items()}


def main() -> None:
    import logging
    logging.disable(logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", nargs="+", required=True)
    ap.add_argument("--review", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--n", type=int, default=15)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--split", choices=["dev", "test", "both"], default="dev",
                    help="which half's samples to write (counts are always written for both)")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    salt_file = a.out / "split_salt"            # the same halves on every run into this folder
    if not salt_file.exists():
        salt_file.write_bytes(os.urandom(16))
    salt = salt_file.read_bytes()
    paths = sorted(p for d in a.real for p in Path(d).glob("*.pdf"))
    with Pool(a.workers) as pool:
        records = pool.map(sweep, paths, chunksize=8)
    chosen = bundles(records, a.n, a.seed)
    in_bundles = {str(p) for _, ps in chosen for p in ps}

    def half(r):
        if r["path"] in in_bundles:
            return "bundles"
        return "dev" if hashlib.sha256(salt + Path(r["path"]).name.encode()).digest()[0] % 2 == 0 else "test"

    result = {"reports": len(records), "errors": sum("error" in r for r in records), "groups": {}}
    samples = {}
    rnd = random.Random(20261219)
    for g in ("bundles", "dev", "test"):
        rs = [r for r in records if "error" not in r and half(r) == g]
        ex = [r for r in rs if r["category"] not in NARRATIVE_CATEGORIES]
        withtitle = [r for r in ex if r.get("title_found")]
        result["groups"][g] = {
            "reports": len(rs), "exam_reports": len(ex), "categories": dict(Counter(r["category"] for r in rs)),
            "title_line_found": len(withtitle), "title_line_dropped": sum(r["title_dropped"] for r in withtitle),
            "lines": sum(r["lines"] for r in ex), "heading_lines_dropped": sum(r["lines_heading_drop"] for r in ex),
            "content_lines_dropped": sum(r["lines_content_drop"] for r in ex),
            "sentences": sum(r["sents"] for r in ex), "sentences_dropped": sum(r["sents_drop"] for r in ex),
            "reports_with_a_dropped_sentence": sum(r["sents_drop"] > 0 for r in ex),
            "sentences_dropped_by_signal": dict(sum((Counter(r["signals"]) for r in ex), Counter())),
        }
        if g != "bundles" and a.split in (g, "both"):
            pool_s = [s for r in ex for s in r["dropped_sent"]]
            pool_c = [s for r in ex for s in r["dropped_content"]]
            pool_h = [s for r in ex for s in r["dropped_heading"]]
            missed = [r["title_missed"] for r in withtitle if r.get("title_missed")]
            samples[g] = {
                "dropped_sentences_distinct": Counter(pool_s).most_common(60),
                "dropped_sentences_random": rnd.sample(pool_s, min(120, len(pool_s))),
                "dropped_content_lines_random": rnd.sample(pool_c, min(60, len(pool_c))),
                "dropped_heading_lines_distinct": Counter(pool_h).most_common(60),
                "title_lines_missed_distinct": Counter(missed).most_common(80),
            }
    if a.review:
        result["replay"] = replay(chosen, a.review)
    (a.out / "own_exam_eval.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    (a.out / "samples.json").write_text(json.dumps(samples, indent=1, ensure_ascii=False))
    print(json.dumps(result, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
