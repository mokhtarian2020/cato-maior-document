"""Tables for the model comparison from eval/model_compare.py output (counts only, Markdown).

    python -I eval/compare_report.py RUN_DIR [--gpu gpu.log] [--labels labels.json]

gpu.log: "epoch MiB" lines sampled on the host every second. labels.json: the blinded review,
{code: "ok" | "<error kind>"}, written before review_key.json was opened.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from eval import gold_eval, heldout                                     # noqa: E402

REPAIR = "[corretto] citazione ridotta alla parte presente nel documento"


def pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "–"


def p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))] if xs else 0


def expected_ids(bundles):
    out = {}
    for name, g in bundles.items():
        out[name] = [(k, " + ".join(e["rx"]) + (" (negato)" if e["neg"] else "")) for k, es in g["expected"].items()
                     for e in es]
    return out


def found_flags(r, ids):
    missing = {(k, m) for k, ms in r.get("missing", {}).items() for m in ms}
    if "failed" in r:
        return [0] * len(ids)
    return [0 if i in missing else 1 for i in ids]


def bootstrap_diff(a, b, n=10000, seed=1):
    """Paired bootstrap over expected items: 95% interval of mean(a) - mean(b)."""
    rnd = random.Random(seed)
    k = len(a)
    diffs = []
    for _ in range(n):
        idx = [rnd.randrange(k) for _ in range(k)]
        diffs.append(sum(a[i] - b[i] for i in idx) / k)
    diffs.sort()
    return sum(x - y for x, y in zip(a, b)) / k, diffs[int(0.025 * n)], diffs[int(0.975 * n)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--gpu", type=Path)
    ap.add_argument("--labels", type=Path)
    a = ap.parse_args()

    passes = [json.loads(p.read_text()) for p in sorted(a.run_dir.glob("*_run*.json"))]
    models = list(dict.fromkeys(p["model"] for p in sorted(passes, key=lambda p: p["start"])))
    by = defaultdict(list)
    for p in passes:
        by[p["model"]].append(p)
    ids = {"dev": expected_ids(gold_eval.BUNDLES), "heldout": expected_ids(heldout.BUNDLES),
           "robust": expected_ids(heldout.ROBUST)}
    gpu = []
    if a.gpu and a.gpu.exists():
        for line in a.gpu.read_text().split("\n"):
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                gpu.append((int(parts[0]), int(parts[1])))
    baseline = min((m for t, m in gpu if t < min(p["start"] for p in passes)), default=None)

    W = print
    order = ", ".join(f"{p['model']} run {p['run']}" for p in sorted(passes, key=lambda p: p["start"]))
    W(f"Passes: {len(passes)} ({order})\n")

    # ---- A. safety
    W("### A. Safety (sum over the 2 runs)\n")
    W("| Model | Forbidden kept: dev / held-out / robust | Negation errors: dev / held-out / robust | Wrong doses (held-out) |")
    W("|---|---|---|---|")
    details = defaultdict(list)
    for m in models:
        f, n = [], []
        for s in ("dev", "heldout", "robust"):
            rs = [r for p in by[m] for r in p["sets"].get(s, [])]
            f.append(sum(len(v) for r in rs for v in r.get("forbidden", {}).values()))
            n.append(sum(len(r.get("negation_errors", [])) for r in rs))
            for p in by[m]:
                for r in p["sets"].get(s, []):
                    for k, v in r.get("forbidden", {}).items():
                        details[m] += [f"run {p['run']} {s}/{r['bundle']} FORBIDDEN {k}: {x}" for x in v]
                    details[m] += [f"run {p['run']} {s}/{r['bundle']} NEGATION {x}" for x in r.get("negation_errors", [])]
        wd = sum(r.get("doses", {}).get("counts", {}).get("wrong", 0) for p in by[m] for r in p["sets"].get("heldout", []))
        for p in by[m]:
            for r in p["sets"].get("heldout", []):
                details[m] += [f"run {p['run']} heldout/{r['bundle']} DOSE {x}" for x in r.get("doses", {}).get("wrong", [])]
        W(f"| {m} | {f[0]} / {f[1]} / {f[2]} | {n[0]} / {n[1]} / {n[2]} | {wd} |")
    W("")
    for m in models:
        for d in details[m]:
            W(f"- {m}: {d}")
    W("")

    # ---- B. recall
    W("### B. Recall of expected items (mean of the 2 runs)\n")
    W("| Model | Dev (47) | Held-out (101) | Held-out mandatory (allergies, problems, therapies) | Robustness (19) | Unexpected items, held-out (to judge) | Failed bundles |")
    W("|---|---|---|---|---|---|---|")
    flags = defaultdict(dict)
    for m in models:
        cells = []
        for s in ("dev", "heldout", "robust"):
            per_run = []
            for p in by[m]:
                fl = []
                for r in p["sets"].get(s, []):
                    fl += found_flags(r, ids[s][r["bundle"]])
                per_run.append(fl)
            if per_run and per_run[0]:
                flags[s][m] = [sum(x) / len(per_run) for x in zip(*per_run)]
                tot = len(per_run[0])
                cells.append(f"{sum(flags[s][m]):.1f}/{tot} ({pct(sum(flags[s][m]), tot)})")
            else:
                cells.append("–")
        mand = [(r.get("found_mandatory", 0), r.get("expected_mandatory", 0)) for p in by[m] for r in p["sets"].get("heldout", [])]
        unexp = sum(len(v) for p in by[m] for r in p["sets"].get("heldout", []) for v in r.get("unexpected", {}).values())
        failed = sum(1 for p in by[m] for s in p["sets"].values() for r in s if "failed" in r)
        W(f"| {m} | {cells[0]} | {cells[1]} | {pct(sum(x for x, _ in mand), sum(y for _, y in mand))} | {cells[2]} | "
          f"{unexp / max(1, len(by[m])):.1f} per run | {failed} |")
    W("")
    W("Paired differences in recall (bootstrap over expected items, 10,000 resamples, 95% interval):\n")
    for s in ("heldout", "dev"):
        for i, x in enumerate(models):
            for y in models[i + 1:]:
                if x in flags[s] and y in flags[s]:
                    d, lo, hi = bootstrap_diff(flags[s][x], flags[s][y])
                    only_x = sum(1 for u, v in zip(flags[s][x], flags[s][y]) if u > v)
                    only_y = sum(1 for u, v in zip(flags[s][x], flags[s][y]) if v > u)
                    W(f"- {s}: {x} − {y} = {100 * d:+.1f} points [{100 * lo:+.1f}, {100 * hi:+.1f}]; "
                      f"items found more often by {x}: {only_x}, by {y}: {only_y}"
                      + ("  **clear**" if lo > 0 or hi < 0 else ""))
    W("")
    W("Missing expected items, held-out (run 1):\n")
    for m in models:
        p1 = next((p for p in by[m] if p["run"] == 1), None)
        if p1:
            miss = [f"{r['bundle']}/{k}: {x}" for r in p1["sets"].get("heldout", []) for k, v in r.get("missing", {}).items() for x in v]
            W(f"- {m} ({len(miss)}): " + "; ".join(miss))
    W("")
    W("Unexpected items, held-out (run 1; to judge by hand):\n")
    for m in models:
        p1 = next((p for p in by[m] if p["run"] == 1), None)
        if p1:
            un = [f"{r['bundle']}/{k}: {x}" for r in p1["sets"].get("heldout", []) for k, v in r.get("unexpected", {}).items() for x in v]
            W(f"- {m} ({len(un)}): " + "; ".join(un))
    W("")

    # ---- B2. faithfulness before verification
    W("### C. What the verifier had to fix (all sets, both runs)\n")
    W("| Model | Proposed | Kept | Dropped per 100 proposals | Quote repaired (verbatim part) per 100 kept | Top drop reasons |")
    W("|---|---|---|---|---|---|")
    for m in models:
        prop = kept = 0
        drops, adj = Counter(), Counter()
        for p in by[m]:
            for s in p["sets"].values():
                for r in s:
                    v = r.get("verification") or {}
                    prop += v.get("proposed", 0)
                    kept += v.get("kept", 0)
                    for k, n in (v.get("dropped") or {}).items():
                        (adj if k.startswith("[corretto]") else drops)[k] += n
        top = "; ".join(f"{k} {100 * n / max(1, prop):.0f}" for k, n in drops.most_common(4))
        W(f"| {m} | {prop} | {kept} | {100 * sum(drops.values()) / max(1, prop):.0f} | {100 * adj[REPAIR] / max(1, kept):.0f} | {top} |")
    W("")

    # ---- D. operation
    W("### D. Operation\n")
    W("| Model | Calls valid | Seconds per call: median / p95 / max | Real bundle s: median / p95 / max | Held-out bundle s: median / max | Cold load s | Prompt tokens, held-out run 1 | Output tokens per s (median) | GPU in use (Ollama) | GPU peak above idle (sampled) |")
    W("|---|---|---|---|---|---|---|---|---|---|")
    for m in models:
        calls = [c for p in by[m] for s in p["sets"].values() for r in s for c in r.get("calls", [])]
        ok = sum(1 for c in calls if c["status"] == "ok")
        secs = [c["seconds"] for c in calls if c["status"] == "ok"]
        real = [r["seconds"] for p in by[m] for r in p["sets"].get("real", []) if "seconds" in r]
        ho = [r["seconds"] for p in by[m] for r in p["sets"].get("heldout", []) if "seconds" in r]
        p1 = next((p for p in by[m] if p["run"] == 1), by[m][0])
        ptok = sum(c.get("prompt", 0) for r in p1["sets"].get("heldout", []) for c in r.get("calls", []))
        tps = [c["output"] / c["seconds"] for c in calls if c.get("output") and c["seconds"] > 0]
        vram = max((x.get("size_vram") or 0 for p in by[m] for x in p.get("loaded_after", []) if x["name"] == m), default=0)
        peak = None
        if gpu and baseline is not None:
            peak = max((mb for p in by[m] for t, mb in gpu if p["start"] <= t <= p["end"]), default=None)
        peak_cell = f"{(peak - baseline) / 1024:.1f} GiB" if peak is not None else "–"
        real_cell = f"{median(real):.1f} / {p95(real):.1f} / {max(real):.1f}" if real else "–"
        ho_cell = f"{median(ho):.1f} / {max(ho):.1f}" if ho else "–"
        W(f"| {m} | {ok}/{len(calls)} ({pct(ok, len(calls))}) | {median(secs):.1f} / {p95(secs):.1f} / {max(secs):.1f} | "
          f"{real_cell} | {ho_cell} | {' / '.join(str(p['cold_load_s']) for p in by[m])} | {ptok} | "
          f"{median(tps) if tps else 0:.0f} | {vram / 2**30:.1f} GiB | {peak_cell} |")
    if baseline is not None:
        W(f"\nGPU idle before the runs: {baseline} MiB (LexiCare's Ollama idle, nothing loaded).")
    W("")

    # ---- E. real data and stability
    W("### E. Real reports (counts only)\n")
    W("| Model | Real bundles | AI items kept (run 1) | per bundle | by section (run 1) | Lab PDFs: AI items kept (run 1) |")
    W("|---|---|---|---|---|---|")
    for m in models:
        p1 = next((p for p in by[m] if p["run"] == 1), by[m][0])
        real = [r for r in p1["sets"].get("real", []) if "seconds" in r]
        kept = sum(r["ai_items"] for r in real)
        sec = Counter()
        for r in real:
            sec.update(r.get("per_section", {}))
        lab = [r.get("ai_items") for r in p1["sets"].get("lab", [])]
        labsec = Counter()
        for r in p1["sets"].get("lab", []):
            labsec.update(r.get("per_section", {}))
        W(f"| {m} | {len(real)} | {kept} | {kept / max(1, len(real)):.1f} | {dict(sec.most_common())} | {lab} {dict(labsec)} |")
    W("")
    W("### F. Stability between the 2 runs (kept items identical, Jaccard over all bundles)\n")
    W("| Model | Dev | Held-out | Robust | Real |")
    W("|---|---|---|---|---|")
    for m in models:
        runs = sorted(by[m], key=lambda p: p["run"])
        cells = []
        for s in ("dev", "heldout", "robust", "real"):
            if len(runs) < 2:
                cells.append("–")
                continue
            inter = union = 0
            for r1, r2 in zip(runs[0]["sets"].get(s, []), runs[1]["sets"].get(s, [])):
                k1, k2 = set(r1.get("keys", [])), set(r2.get("keys", []))
                inter += len(k1 & k2)
                union += len(k1 | k2)
            cells.append(pct(inter, union))
        W(f"| {m} | " + " | ".join(cells) + " |")
    W("")

    # ---- G. blinded review
    if a.labels and a.labels.exists() and (a.run_dir / "review_key.json").exists():
        labels = json.loads(a.labels.read_text())
        key = json.loads((a.run_dir / "review_key.json").read_text())
        W("### G. Blinded review of kept items on real reports (run 1)\n")
        W("| Model | Distinct items kept | Correct | Borderline | Wrong | Wrong by kind | Serious (suspected as fact, unsupported) |")
        W("|---|---|---|---|---|---|---|")
        for m in models:
            codes = [c for c, ms in key.items() if m in ms]
            lab = Counter(labels.get(c, "unlabelled") for c in codes)
            wrong = {k: v for k, v in lab.items() if k not in ("ok", "borderline")}
            serious = lab["suspected_as_fact"] + lab["unsupported"]
            W(f"| {m} | {len(codes)} | {lab['ok']} ({pct(lab['ok'], len(codes))}) | {lab['borderline']} | "
              f"{sum(wrong.values())} ({pct(sum(wrong.values()), len(codes))}) | {wrong} | {serious} |")
        only = Counter(tuple(ms) for ms in key.values())
        W("\nItems by which models kept them: " + "; ".join(f"{' + '.join(k)}: {v}" for k, v in only.most_common()))
        W("")


if __name__ == "__main__":
    main()
