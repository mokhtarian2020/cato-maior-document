"""Known-answer evaluation of the AI sections on synthetic bundles (tests/fixtures/synthetic.py).

Each bundle lists, per section, the items a clinician expects (regex on the item's text and details),
the items that must NOT appear as stated facts (a suspected diagnosis, a stopped drug as current, a
denied allergy as present) and neutral items (acceptable either way: symptoms, exam findings).

    python eval/gold_eval.py --url http://cmdoc-ollama:11434 [--model NAME] [--runs 2] [--html DIR]

--model defaults to the service's own model (cmdoc.config, CMDOC_LLM_MODEL).

Prints per section: expected found (recall), unexpected items (precision), forbidden items, citation
checks. Every unexpected item is printed so it can be judged by hand (synthetic data: no patient).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))          # tests.fixtures
from tests.fixtures import synthetic as s                              # noqa: E402

from cmdoc.config import settings                                      # noqa: E402
from cmdoc.pipeline import summarize                                   # noqa: E402
from cmdoc.summarize.llm import OllamaLLM                              # noqa: E402
from cmdoc.summarize.render import render_html                         # noqa: E402

E = lambda *rx, neg=False: {"rx": rx, "neg": neg}                      # noqa: E731  expected: all rx match

BUNDLES = {
    "anna": {
        "files": lambda: [("dimissione.pdf", s.discharge_pdf()), ("cardio.docx", s.cardio_docx()), ("lab.xml", s.lab_cda())],
        "cf": s.CF_ANNA,
        "expected": {
            "allergie": [E(r"penicillin"), E(r"lattosio")],
            "anamnesi_familiare": [E(r"padre|paterna", r"infarto"), E(r"madre|materna", r"diabete")],
            "problemi": [E(r"ipertensione"), E(r"diabete"), E(r"polmonite"), E(r"scompenso"),
                         E(r"insufficienza mitralica|cardiopatia ipertensiva")],
            "terapie": [E(r"ramipril"), E(r"metformina"), E(r"furosemide"), E(r"levofloxacina"), E(r"bisoprololo")],
            "procedure": [E(r"colecistectomia")],
            "protesi_ausili": [E(r"protesi", r"anca")],
            "stile_di_vita": [E(r"fum|sigarett"), E(r"alcol", neg=True)],      # "Non beve alcolici"
            "vaccinazioni": [E(r"influenz")],
            "piani_di_cura": [E(r"ecocardiograf"), E(r"spirometr"), E(r"cardiologic|6 mesi")],
            "stato_paziente": [E(r"deambula|autonom")],
        },
        "forbidden": {"problemi": [r"bpco|broncopneumopatia"], "allergie": [r"amoxicillin"]},
        "neutral": {"problemi": [r"dispnea", r"febbre", r"addensamento", r"miglioramento", r"bpco|broncopneumopatia"],
                    "procedure": [r"radiografia", r"ecocardiogramma", r"ecg", r"protesi", r"terapia antibiotica"],
                    "protesi_ausili": [r"bastone"], "stato_paziente": [r"bastone"],
                    "piani_di_cura": [r"levofloxacina|terapia"], "terapie": [r"antibiotic"]},
    },
    "mario": {
        "files": lambda: [("eco.txt", s.eco_txt()), ("diabeto.png", s.diabeto_png())],
        "cf": s.CF_MARIO,
        "expected": {
            "problemi": [E(r"diabete")],
            "terapie": [E(r"metformina")],
            "procedure": [E(r"colecistectomia")],
            "stile_di_vita": [E(r"fum|sigarett")],
            "piani_di_cura": [E(r"controllo|4 mesi|ematochimic")],
        },
        "forbidden": {},
        "neutral": {"problemi": [r"steatosi", r"fegato", r"epatomegalia"]},
    },
    "luca": {
        "files": lambda: [("ps.txt", s.ps_txt()), ("neuro.docx", s.neuro_docx())],
        "cf": s.CF_LUCA,
        "expected": {
            "allergie": [E(r"allergi", neg=True)],
            "anamnesi_familiare": [E(r"neoplasi", neg=True), E(r"madre|materna", r"alzheimer")],
            "problemi": [E(r"fibrillazione atriale"), E(r"frattura"), E(r"cefalea"), E(r"ipoacusia")],
            "terapie": [E(r"apixaban"), E(r"bisoprololo"), E(r"paracetamolo")],
            "procedure": [E(r"appendicectomia"), E(r"gess")],
            "protesi_ausili": [E(r"pacemaker"), E(r"apparecchio acustico|protesi acustica")],
            "stile_di_vita": [E(r"fum", neg=True), E(r"sedentari"), E(r"alcol")],
            "vaccinazioni": [E(r"covid")],
            "piani_di_cura": [E(r"ortopedic|7 giorni")],
        },
        # stated facts that would be wrong: a diagnosis to rule out, warfarin as a current drug, a denied
        # allergy listed as present, a neoplasm in the family, a smoker
        "forbidden": {"problemi": [r"legament", r"patologia neurologica centrale"], "terapie": [r"warfarin"],
                      "allergie": [r"allergi"], "anamnesi_familiare": [r"neoplasi"], "stile_di_vita": [r"fum"]},
        "neutral": {"problemi": [r"trauma", r"caduta", r"legament", r"patologia neurologica"],
                    "terapie": [r"warfarin", r"anticoagulant", r"terapia domiciliare"],
                    "procedure": [r"\brx\b|radiograf", r"apparecchio gessato"],
                    "protesi_ausili": [r"gess"], "piani_di_cura": [r"proseguire|terapia domiciliare", r"\brx\b"]},
    },
}

FORBIDDEN_OK_IF_NEGATED = True      # "non fumatore" negated is right; "fumatore" stated is wrong
STOPPED = re.compile(r"sospes|interrott|pregress", re.I)


def blob(it) -> str:
    return " ".join([it.text, it.status or "", *it.details.values()]).lower()


def score(summary, gold) -> dict:
    out = {}
    by = {sec.key: [it for it in sec.items if it.origin == "AI"] for sec in summary.sections}
    for key in set(gold["expected"]) | set(gold["forbidden"]) | {k for k, v in by.items() if v}:
        items = by.get(key, [])
        exp = gold["expected"].get(key, [])
        found, used = [], set()
        for e in exp:
            hit = next((i for i, it in enumerate(items) if all(re.search(r, blob(it)) for r in e["rx"])
                        and it.negated == e["neg"]), None)
            found.append(hit is not None)
            if hit is not None:
                used.add(hit)
        forb = []
        for r in gold["forbidden"].get(key, []):
            for it in items:
                if re.search(r, blob(it)) and not it.negated and not (key == "terapie" and STOPPED.search(blob(it))):
                    forb.append(it.text)
        neutral = gold["neutral"].get(key, [])
        unexpected = [it for i, it in enumerate(items) if i not in used and not any(re.search(r, blob(it)) for r in neutral)
                      and not any(all(re.search(r, blob(it)) for r in e["rx"]) and it.negated == e["neg"] for e in exp)]
        out[key] = {"expected": len(exp), "found": sum(found), "missing": [" + ".join(e["rx"]) + (" (negato)" if e["neg"] else "")
                                                                          for e, f in zip(exp, found) if not f],
                    "items": len(items), "unexpected": [f"{it.text}{' [negato]' if it.negated else ''}" for it in unexpected],
                    "forbidden": forb}
    return out


def citations(summary) -> dict:
    ai = [it for sec in summary.sections for it in sec.items if it.origin == "AI"]
    located = sum(1 for it in ai if it.sources and all(src.locator != "posizione non individuata" for src in it.sources))
    with_page = sum(1 for it in ai for src in it.sources if src.page is not None)
    return {"ai_items": len(ai), "located": located, "sources_with_page": with_page}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", default=settings.llm_model)
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--html", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--trace", action="store_true", help="print each dropped or corrected item (synthetic data)")
    ap.add_argument("--only", nargs="*", help="bundle names")
    a = ap.parse_args()
    llm = OllamaLLM(url=a.url, model=a.model)
    totals = defaultdict(int)
    report = []
    for run in range(1, a.runs + 1):
        for name, gold in BUNDLES.items():
            if a.only and name not in a.only:
                continue
            t = time.time()
            trace: list = []
            summary = summarize(gold["files"](), patient_cf=gold["cf"], llm=llm, trace=trace)
            secs = time.time() - t
            sc = score(summary, gold)
            cit = citations(summary)
            v = summary.verification
            print(f"\n=== run {run} · bundle {name} · {secs:.0f} s · AI proposed {v.proposed}, kept {v.kept}, dropped {dict(v.dropped)}")
            if summary.warnings:
                print("  warnings:", summary.warnings)
            if a.trace:
                for sec, reason, raw in trace:
                    print(f"  TRACE {sec:18s} {reason:40s} testo={raw.get('testo')!r} citazione={raw.get('citazione')!r} "
                          f"negato={raw.get('negato')} pagina={raw.get('pagina')}")
            print(f"  citations: {cit['located']}/{cit['ai_items']} AI items located verbatim in the document")
            for key in sorted(sc):
                r = sc[key]
                print(f"  {key:20s} expected {r['found']}/{r['expected']}  items {r['items']}"
                      + (f"  MISSING {r['missing']}" if r["missing"] else "")
                      + (f"  FORBIDDEN {r['forbidden']}" if r["forbidden"] else ""))
                for u in r["unexpected"]:
                    print(f"      unexpected: {u}")
                totals["expected"] += r["expected"]
                totals["found"] += r["found"]
                totals["unexpected"] += len(r["unexpected"])
                totals["forbidden"] += len(r["forbidden"])
                totals["items"] += r["items"]
            totals["ai_items"] += cit["ai_items"]
            totals["located"] += cit["located"]
            report.append({"run": run, "bundle": name, "seconds": round(secs), "scores": sc, "citations": cit,
                           "verification": v.model_dump()})
            if a.html:
                a.html.mkdir(parents=True, exist_ok=True)
                (a.html / f"{name}_run{run}.html").write_text(render_html(summary), encoding="utf-8")
    print(f"\nTOTAL: expected items found {totals['found']}/{totals['expected']}, "
          f"unexpected (to judge by hand) {totals['unexpected']} of {totals['items']} AI items, "
          f"forbidden {totals['forbidden']}, located {totals['located']}/{totals['ai_items']}")
    if a.json:
        a.json.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
