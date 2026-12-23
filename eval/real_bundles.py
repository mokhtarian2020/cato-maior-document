"""Full summaries of real same-patient bundles, with the local AI. Real data: run with no internet, write
only outside the repository. Prints counts and AI items with digits and capitalised names masked.

    python eval/real_bundles.py DIR... --url http://cmdoc-ollama:11434 --n 20 --out /scratch/real
"""

from __future__ import annotations

import argparse
import json
import random
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

from cmdoc.config import settings
from cmdoc.lexicare import pdf_parser
from cmdoc.pipeline import summarize
from cmdoc.summarize.llm import OllamaLLM


def mask(s: str) -> str:
    s = re.sub(r"\d", "9", s or "")
    return re.sub(r"\b[A-ZÀ-Ý][A-ZÀ-Ý']+(?:\s+[A-ZÀ-Ý][A-ZÀ-Ý']+)+\b|\b[A-Z][a-zà-ÿ]+\s+[A-Z][a-zà-ÿ]+\b", "[Nome]", s)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", default=settings.llm_model)     # the service's own model
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    import logging
    logging.disable(logging.WARNING)

    by_cf: dict[str, list[Path]] = defaultdict(list)
    for p in sorted(x for d in a.dirs for x in Path(d).glob("*.pdf")):
        cf = pdf_parser.extract_metadata(p.read_bytes()).get("codice_fiscale")
        if cf:
            by_cf[cf.upper()].append(p)
    patients = sorted(cf for cf, ps in by_cf.items() if len(ps) >= 2)
    print(f"patients with 2+ reports: {len(patients)} (of {len(by_cf)} with a codice fiscale)")
    rnd = random.Random(a.seed)
    chosen = rnd.sample(patients, min(a.n, len(patients)))

    llm = OllamaLLM(url=a.url, model=a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    per_section, drops, origins = Counter(), Counter(), Counter()
    proposed = kept = 0
    secs_all = []
    review = []
    for k, cf in enumerate(chosen, 1):
        paths = rnd.sample(by_cf[cf], min(3, len(by_cf[cf])))
        files = [(p.name, p.read_bytes()) for p in paths]
        if sum(len(b) for _, b in files) > 10 * 1024 * 1024:
            continue
        t = time.time()
        s = summarize(files, patient_cf=cf, llm=llm)
        secs = time.time() - t
        secs_all.append(secs)
        (a.out / f"bundle{k:02d}.json").write_text(s.model_dump_json(indent=1), encoding="utf-8")
        proposed += s.verification.proposed
        kept += s.verification.kept
        drops.update(s.verification.dropped)
        for sec in s.sections:
            for it in sec.items:
                origins[it.origin] += 1
                if it.origin == "AI":
                    per_section[sec.key] += 1
                    review.append((k, sec.key, mask(it.text), it.negated, mask(it.sources[0].quote)[:140] if it.sources else ""))
        print(f"bundle {k:02d}: {len(files)} reports, {secs:.0f} s, AI proposed {s.verification.proposed}, kept "
              f"{s.verification.kept}, warnings {len(s.warnings)}")
    print(f"\nbundles {len(secs_all)}; seconds per bundle: median {sorted(secs_all)[len(secs_all) // 2]:.0f}, "
          f"max {max(secs_all):.0f}")
    print(f"items: {dict(origins)}; AI items per section: {dict(per_section)}")
    print(f"AI proposed {proposed}, kept {kept}, dropped by the verifier: {dict(drops)}")
    print("\nAI items to review (bundle, section, text [negato], quote):")
    for r in review:
        print(f"  {r[0]:02d} {r[1]:18s} {r[2][:90]}{' [negato]' if r[3] else ''}  ‹{r[4]}›")
    (a.out / "review.json").write_text(json.dumps(review, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
