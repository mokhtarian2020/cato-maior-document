"""Model comparison (docs/MODEL_COMPARISON.md): every test set × model × run, same pipeline and settings.

    python -I eval/model_compare.py --url http://cmdoc-ollama:11434 --out /scratch/compare \\
        --models qwen3:8b alibayram/medgemma:latest medgemma2:e4b --real /data/storage --lab /data/lab

Order: the models forward, then backward (A B C C B A), so no model always runs first or last.
Before each pass every model is unloaded, then one warm-up call (excluded) measures the cold load.

Output, outside the repository: one JSON per pass. Synthetic sets carry item texts (invented patients);
real sets carry counts and hashes only. Real kept items go to review_items.json, masked and shuffled
under random codes, with the model in a separate review_key.json (blinded review).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

import httpx                                                             # noqa: E402

from cmdoc.lexicare import pdf_parser                                   # noqa: E402
from cmdoc.pipeline import summarize                                    # noqa: E402
from cmdoc.summarize.llm import LLMContextError, LLMError, OllamaLLM    # noqa: E402
from eval import gold_eval, heldout, heldout2                           # noqa: E402
from cmdoc.extract import extract                                      # noqa: E402
from cmdoc.lexicare.report_segmenter import line_kind                  # noqa: E402
from cmdoc.summarize.verify import _HEADING_KINDS, _quote_lines         # noqa: E402
from cmdoc.understand import NARRATIVE_CATEGORIES, _metadata            # noqa: E402
from cmdoc.understand.locate import locate                             # noqa: E402
from cmdoc.understand.pseudonymize import Pseudonymizer                # noqa: E402
from eval.gold_eval import blob, citations, score                       # noqa: E402

DOSE_LIKE = re.compile(r"\d+(?:[,.]\d+)?\s*(?:mg|mcg|µg|g|ui|unità|ml)\b", re.I)


def mask(s: str) -> str:
    s = re.sub(r"\d", "9", s or "")
    return re.sub(r"\b[A-ZÀ-Ý][A-ZÀ-Ý']+(?:\s+[A-ZÀ-Ý][A-ZÀ-Ý']+)+\b|\b[A-Z][a-zà-ÿ]+\s+[A-Z][a-zà-ÿ]+\b", "[Nome]", s)


class Counting:
    """Wraps the model: per call its time, tokens and outcome (ok, schema incomplete, context, error)."""

    def __init__(self, llm: OllamaLLM):
        self.llm = llm
        self.calls: list[dict] = []

    def info(self):
        return self.llm.info()

    def extract(self, system, user, schema):
        t = time.time()
        n = len(self.llm.calls)
        rec = {"chars": len(system) + len(user)}
        try:
            out = self.llm.extract(system, user, schema)
            ok = isinstance(out, dict) and all(isinstance(out.get(k), list) for k in schema["properties"])
            rec["status"] = "ok" if ok else "schema"
            return out
        except LLMContextError:
            rec["status"] = "context"
            raise
        except LLMError as e:
            rec["status"] = "error:" + str(e)[:60]
            raise
        finally:
            rec["seconds"] = round(time.time() - t, 2)
            if len(self.llm.calls) > n:
                rec["prompt"], rec["output"] = self.llm.calls[-1]
            self.calls.append(rec)


def ai_items(summary) -> list:
    return [(sec.key, it) for sec in summary.sections for it in sec.items if it.origin == "AI"]


def item_key(sec, it) -> str:
    return f"{sec}|{it.text.lower()}|{it.negated}"


def negation_errors(summary, gold) -> list[str]:
    by = defaultdict(list)
    for sec, it in ai_items(summary):
        by[sec].append(it)
    out = []
    for key, exps in gold["expected"].items():
        for e in exps:
            if e["rx"] == (".",):
                continue
            for it in by.get(key, []):
                if all(re.search(r, blob(it)) for r in e["rx"]) and it.negated != e["neg"]:
                    out.append(f"{key}: {it.text} [negato={it.negated}, atteso {e['neg']}]")
    return out


def dose_check(summary, gold) -> dict:
    res, wrong = Counter(), []
    ther = [it for sec, it in ai_items(summary) if sec == "terapie"]
    for drug, dose in gold.get("doses", {}).items():
        for it in ther:
            b = blob(it)
            if not re.search(drug, b):
                continue
            if re.search(dose, b):
                res["correct"] += 1
            elif DOSE_LIKE.search(b):
                res["wrong"] += 1
                wrong.append(f"{it.text} | {' '.join(str(v) for v in it.details.values())}")
            else:
                res["absent"] += 1
    return {"counts": dict(res), "wrong": wrong}


def run_gold(name, gold, llm, keep_text=True) -> dict:
    wrapped = Counting(llm)
    t = time.time()
    try:
        summary = summarize(gold["files"](), patient_cf=gold["cf"], llm=wrapped)
    except Exception as e:                                   # a failed bundle is a result, not a crash
        return {"bundle": name, "failed": f"{type(e).__name__}: {str(e)[:100]}", "calls": wrapped.calls}
    secs = time.time() - t
    sc = score(summary, gold)
    items = ai_items(summary)
    return {
        "bundle": name, "seconds": round(secs, 1), "calls": wrapped.calls,
        "verification": summary.verification.model_dump(), "warnings": len(summary.warnings),
        "ai_warnings": [w for w in summary.warnings if w.startswith("Sezioni AI")],
        "expected": sum(r["expected"] for r in sc.values()), "found": sum(r["found"] for r in sc.values()),
        "found_mandatory": sum(sc[k]["found"] for k in ("allergie", "problemi", "terapie") if k in sc),
        "expected_mandatory": sum(sc[k]["expected"] for k in ("allergie", "problemi", "terapie") if k in sc),
        "missing": {k: r["missing"] for k, r in sc.items() if r["missing"]},
        "unexpected": {k: r["unexpected"] for k, r in sc.items() if r["unexpected"]},
        "forbidden": {k: r["forbidden"] for k, r in sc.items() if r["forbidden"]},
        "negation_errors": negation_errors(summary, gold),
        "doses": dose_check(summary, gold),
        "citations": citations(summary),
        "ai_items": len(items),
        "keys": [item_key(s, it) for s, it in items] if keep_text else [],
    }


def real_bundles(dirs, n, seed, exclude_seed=None):
    """The same selection as eval/real_bundles.py (same seed, same order of random draws).
    exclude_seed: leave out the patients that seed chose (round 2 must not reuse round 1's patients)."""
    by_cf: dict[str, list[Path]] = defaultdict(list)
    for p in sorted(x for d in dirs for x in Path(d).glob("*.pdf")):
        cf = pdf_parser.extract_metadata(p.read_bytes()).get("codice_fiscale")
        if cf:
            by_cf[cf.upper()].append(p)
    patients = sorted(cf for cf, ps in by_cf.items() if len(ps) >= 2)
    if exclude_seed is not None:
        old = set(random.Random(exclude_seed).sample(patients, min(n, len(patients))))
        patients = [cf for cf in patients if cf not in old]
    rnd = random.Random(seed)
    chosen = rnd.sample(patients, min(n, len(patients)))
    out = []
    for k, cf in enumerate(chosen, 1):
        paths = rnd.sample(by_cf[cf], min(3, len(by_cf[cf])))
        if sum(p.stat().st_size for p in paths) > 10 * 1024 * 1024:
            continue
        out.append((k, cf, paths))
    return len(patients), out


def run_real(k, cf, paths, llm, review, model, run) -> dict:
    wrapped = Counting(llm)
    files = [(f"r{i}.pdf", p.read_bytes()) for i, p in enumerate(paths)]
    t = time.time()
    try:
        s = summarize(files, patient_cf=cf, llm=wrapped)
    except Exception as e:
        return {"bundle": k, "failed": type(e).__name__, "calls": wrapped.calls}
    secs = time.time() - t
    items = ai_items(s)
    if review is not None:
        for sec, it in items:
            review.append({"model": model, "run": run, "bundle": k, "section": sec, "text": mask(it.text),
                           "negated": it.negated, "status": mask(it.status or ""),
                           "quote": mask(it.sources[0].quote)[:240] if it.sources else "",
                           "flags": source_flags(it, s, files)})
    return {"bundle": k, "reports": len(files), "seconds": round(secs, 1), "calls": wrapped.calls,
            "verification": s.verification.model_dump(), "per_section": dict(Counter(sec for sec, _ in items)),
            "ai_items": len(items), "citations": citations(s),
            "ai_warnings": len([w for w in s.warnings if w.startswith("Sezioni AI")]),
            "keys": [hashlib.sha256(item_key(sec, it).encode()).hexdigest()[:16] for sec, it in items]}


def source_flags(it, summary, files) -> str:
    """What the masked review sheet hides, read from the source (round 1 lesson: masked all-caps lines
    were taken for exam headings, and 6 were the patient's name). Flags only, never text."""
    if not it.sources:
        return ""
    src = it.sources[0]
    info = next((d for d in summary.documents if d.document_id == src.document_id), None)
    data = next((b for _, b in files if info and hashlib.sha256(b).hexdigest() == info.sha256), None)
    if data is None:
        return "source?"
    doc = extract(data, document_id="F")
    meta = _metadata(doc)
    flags = ["exam report" if (meta.get("report_category") or "none") not in NARRATIVE_CATEGORIES else "narrative"]
    loc = locate(src.quote, doc)
    if loc is None:
        flags.append("quote not found")
    elif all(line_kind(l) in _HEADING_KINDS for l in _quote_lines(src.quote, doc.pages[loc.page_index].text, loc.line)
             if l.strip()):
        flags.append("heading/admin line")
    if re.search(r"\[(?:CF|PAZIENTE|EMAIL|TELEFONO|INDIRIZZO)_\d+\]",
                 Pseudonymizer([meta.get("patient_name")]).apply(src.quote)):
        flags.append("PERSONAL DATA in quote")
    return ", ".join(flags)


def unload_all(url: str) -> None:
    with httpx.Client(timeout=60) as c:
        for m in c.get(f"{url}/api/ps").json().get("models", []):
            c.post(f"{url}/api/generate", json={"model": m["name"], "keep_alive": 0})
        for _ in range(30):
            if not c.get(f"{url}/api/ps").json().get("models"):
                return
            time.sleep(1)


def loaded(url: str) -> list:
    with httpx.Client(timeout=30) as c:
        return [{"name": m["name"], "size_vram": m.get("size_vram"), "size": m.get("size"),
                 "context": m.get("context_length")} for m in c.get(f"{url}/api/ps").json().get("models", [])]


def main() -> None:
    import logging
    logging.disable(logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--sets", nargs="+", default=["dev", "heldout", "heldout2", "robust", "real", "lab"])
    ap.add_argument("--real", nargs="*", default=[])
    ap.add_argument("--lab", nargs="*", default=[])
    ap.add_argument("--n", type=int, default=15)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--exclude-seed", type=int, help="leave out the patients this seed chose")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)

    real = []
    if "real" in a.sets:
        n_pat, real = real_bundles(a.real, a.n, a.seed, a.exclude_seed)
        print(f"real: {n_pat} patients with 2+ reports; {len(real)} bundles", flush=True)
    labs = sorted(p for d in a.lab for p in Path(d).glob("*.pdf")) if "lab" in a.sets else []

    order = []
    for r in range(a.runs):
        order += [(m, r + 1) for m in (a.models if r % 2 == 0 else list(reversed(a.models)))]
    review: list = []
    for model, run in order:
        unload_all(a.url)
        llm = OllamaLLM(url=a.url, model=model)
        t = time.time()
        llm.extract("Rispondi in JSON.", "Elenca i colori citati: rosso.",
                    {"type": "object", "properties": {"x": {"type": "array", "items": {"type": "string"}}}, "required": ["x"]})
        cold = round(time.time() - t, 1)
        llm.calls.clear()
        res = {"model": model, "run": run, "info": llm.info().version, "can_think": llm.can_think(),
               "cold_load_s": cold, "start": time.time(), "sets": {}}
        print(f"\n=== {model} run {run}: cold load {cold} s", flush=True)
        for set_name, bundles in (("dev", gold_eval.BUNDLES), ("heldout", heldout.BUNDLES),
                                  ("heldout2", heldout2.BUNDLES), ("robust", heldout.ROBUST)):
            if set_name not in a.sets:
                continue
            res["sets"][set_name] = []
            for name, gold in bundles.items():
                r = run_gold(name, gold, llm)
                res["sets"][set_name].append(r)
                print(f"  {set_name:8} {name:16} {r.get('seconds', '-')} s found {r.get('found')}/{r.get('expected')} "
                      f"forbidden {sum(len(v) for v in r.get('forbidden', {}).values())} "
                      f"neg-err {len(r.get('negation_errors', []))} {r.get('failed', '')}", flush=True)
        if real:
            res["sets"]["real"] = [run_real(k, cf, paths, llm, review if run == 1 else None, model, run)
                                   for k, cf, paths in real]
            secs = [r["seconds"] for r in res["sets"]["real"] if "seconds" in r]
            print(f"  real     {len(secs)} bundles, median {sorted(secs)[len(secs) // 2]} s, max {max(secs)} s", flush=True)
        if labs:
            res["sets"]["lab"] = [run_real(i, None, [p], llm, None, model, run) for i, p in enumerate(labs, 1)]
            print(f"  lab      AI items kept {[r.get('ai_items') for r in res['sets']['lab']]}", flush=True)
        res["end"] = time.time()
        res["loaded_after"] = loaded(a.url)
        (a.out / f"{model.replace('/', '_').replace(':', '_')}_run{run}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    unload_all(a.url)

    if review:
        groups: dict[tuple, list[str]] = {}
        for r in review:                     # the same item from several models is judged once
            g = (r["bundle"], r["section"], r["text"], r["negated"], r["status"], r["quote"], r.get("flags", ""))
            groups.setdefault(g, []).append(r["model"])
        rows = list(groups.items())
        random.Random().shuffle(rows)
        key, sheet = {}, []
        for i, (g, models) in enumerate(rows, 1):
            code = f"R{i:03d}"
            key[code] = sorted(set(models))
            sheet.append({"code": code, **dict(zip(("bundle", "section", "text", "negated", "status", "quote", "flags"), g))})
        sheet.sort(key=lambda r: (r["bundle"], r["section"], r["code"]))     # by bundle, models mixed
        (a.out / "review_items.json").write_text(json.dumps(sheet, ensure_ascii=False, indent=1), encoding="utf-8")
        (a.out / "review_key.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
    print("\ndone", flush=True)


if __name__ == "__main__":
    main()
