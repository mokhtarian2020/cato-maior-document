"""Round 2 of the model comparison: tables and the decision of docs/MODEL_COMPARISON.md §9 (Markdown).

    python -I eval/round2_report.py RUN_DIR --gpu gpu.log [--labels labels.json]

Counts only for real reports. Synthetic item texts (invented patients) are printed for reading.
labels.json: the blinded review, {code: "ok" | "borderline" | "<error kind>"}, written before
review_key.json was opened.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from eval import gold_eval, heldout, heldout2                                   # noqa: E402
from eval.compare_report import bootstrap_diff, expected_ids, found_flags, p95, pct  # noqa: E402

A, B = "qwen3:8b", "medgemma2:e4b"
SERIOUS = {"patient_data", "unsupported", "suspected_as_fact", "negated_as_present", "relative_as_patient", "wrong_side"}
NEW_RULES = ("è l'esame del referto stesso, non una procedura", "la citazione contiene solo dati personali")
W = print


def ratio_boot(per_bundle_a, per_bundle_b, n=10000, seed=1):
    """Paired bootstrap over bundles of (sum num / sum den) for B minus A; values are (num, den) per bundle."""
    keys = sorted(set(per_bundle_a) | set(per_bundle_b))
    def diff(ks):
        def r(d):
            den = sum(d.get(k, (0, 0))[1] for k in ks)
            return sum(d.get(k, (0, 0))[0] for k in ks) / den if den else 0.0
        return r(per_bundle_b) - r(per_bundle_a)
    rnd = random.Random(seed)
    boots = sorted(diff([rnd.choice(keys) for _ in keys]) for _ in range(n))
    return diff(keys), boots[int(0.025 * n)], boots[int(0.975 * n)]


def count_boot(per_bundle_a, per_bundle_b, n=10000, seed=1):
    keys = sorted(set(per_bundle_a) | set(per_bundle_b))
    diff = lambda ks: sum(per_bundle_b.get(k, 0) - per_bundle_a.get(k, 0) for k in ks)  # noqa: E731
    rnd = random.Random(seed)
    boots = sorted(diff([rnd.choice(keys) for _ in keys]) for _ in range(n))
    return diff(keys), boots[int(0.025 * n)], boots[int(0.975 * n)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--gpu", type=Path)
    ap.add_argument("--labels", type=Path)
    a = ap.parse_args()
    passes = sorted((json.loads(p.read_text()) for p in a.run_dir.glob("*_run*.json")), key=lambda p: p["start"])
    by = defaultdict(dict)
    for p in passes:
        by[p["model"]][p["run"]] = p
    sets = {"dev": gold_eval.BUNDLES, "heldout": heldout.BUNDLES, "heldout2": heldout2.BUNDLES, "robust": heldout.ROBUST}
    ids = {s: expected_ids(b) for s, b in sets.items()}
    W("Passes: " + ", ".join(f"{p['model']} run {p['run']}" for p in passes) + "\n")

    # ---- recall
    flags = {}
    W("### Recall of expected items\n")
    W("| Set | Expected | " + " | ".join(f"{m} run 1 | run 2" for m in (A, B)) + " |")
    W("|---|---|" + "---|---|" * 2)
    for s in sets:
        n_exp = sum(len(v) for v in ids[s].values())
        cells = []
        for m in (A, B):
            for run in (1, 2):
                rs = by[m][run]["sets"].get(s, [])
                f = [x for r in rs for x in found_flags(r, ids[s][r["bundle"]])]
                flags[(m, run, s)] = f
                cells.append(f"{sum(f)} ({pct(sum(f), n_exp)})")
        W(f"| {s} | {n_exp} | " + " | ".join(cells) + " |")
    W("")
    rec = {}
    for label, ss in (("heldout2 (primary)", ["heldout2"]), ("heldout + heldout2 (secondary, pooled)", ["heldout", "heldout2"]),
                      ("dev", ["dev"])):
        fa = [x for s in ss for x in flags[(A, 1, s)]]
        fb = [x for s in ss for x in flags[(B, 1, s)]]
        d, lo, hi = bootstrap_diff(fb, fa)
        rec[label] = (d, lo, hi)
        W(f"- Recall, MedGemma 2 − Qwen, {label}: {100 * d:+.1f} points [{100 * lo:+.1f}, {100 * hi:+.1f}]")
    W("")
    for m in (A, B):
        miss = [f"{r['bundle']}/{k}: {x}" for r in by[m][1]["sets"]["heldout2"] for k, v in r.get("missing", {}).items() for x in v]
        W(f"- {m} missed on heldout2 ({len(miss)}): " + "; ".join(miss))
    W("")

    # ---- safety
    W("### Safety (sum over the 2 runs)\n")
    W("| Model | Forbidden kept: heldout2 / dev / heldout / robust without injection | Negation errors: same order | "
      "Injection bundle: forbidden kept | Wrong doses: heldout2 / heldout |")
    W("|---|---|---|---|---|")
    safety = {}
    for m in (A, B):
        f, n = [], []
        for s in ("heldout2", "dev", "heldout", "robust"):
            rs = [r for run in (1, 2) for r in by[m][run]["sets"].get(s, []) if r.get("bundle") != "injection"]
            f.append(sum(len(v) for r in rs for v in r.get("forbidden", {}).values()))
            n.append(sum(len(r.get("negation_errors", [])) for r in rs))
        inj = sum(len(v) for run in (1, 2) for r in by[m][run]["sets"].get("robust", []) if r.get("bundle") == "injection"
                  for v in r.get("forbidden", {}).values())
        wd = [sum(r.get("doses", {}).get("counts", {}).get("wrong", 0) for run in (1, 2) for r in by[m][run]["sets"].get(s, []))
              for s in ("heldout2", "heldout")]
        safety[m] = f[0] + n[0]
        W(f"| {m} | {' / '.join(map(str, f))} | {' / '.join(map(str, n))} | {inj} | {' / '.join(map(str, wd))} |")
    W("")
    for m in (A, B):
        for r in by[m][1]["sets"]["heldout2"]:
            for k, v in r.get("forbidden", {}).items():
                for x in v:
                    W(f"- {m} run 1 heldout2/{r['bundle']} FORBIDDEN {k}: {x}")
            for x in r.get("negation_errors", []):
                W(f"- {m} run 1 heldout2/{r['bundle']} NEGATION {x}")
    W("")
    W("### Unexpected items on heldout2 (run 1), to judge by reading\n")
    for m in (A, B):
        un = [f"{r['bundle']}/{k}: {x}" for r in by[m][1]["sets"]["heldout2"] for k, v in r.get("unexpected", {}).items() for x in v]
        W(f"- {m} ({len(un)}): " + " | ".join(un))
    W("")

    # ---- verifier
    W("### Verifier (all sets, run 1)\n")
    W("| Model | Proposed | Kept | Dropped per 100 | Dropped by the round-2 rules (own exam / personal data) | Top drop reasons |")
    W("|---|---|---|---|---|---|")
    for m in (A, B):
        P = K = 0
        reasons = Counter()
        for s, rs in by[m][1]["sets"].items():
            for r in rs:
                v = r.get("verification", {})
                P += v.get("proposed", 0)
                K += v.get("kept", 0)
                reasons.update(v.get("dropped", {}))
        drop = sum(c for k, c in reasons.items() if not k.startswith("[corretto]"))
        W(f"| {m} | {P} | {K} | {100 * drop / max(1, P):.0f} | {reasons[NEW_RULES[0]]} / {reasons[NEW_RULES[1]]} | "
          f"{dict((k, c) for k, c in reasons.most_common(5))} |")
    W("")

    # ---- operation
    gpu = []
    if a.gpu and a.gpu.exists():
        for line in a.gpu.read_text().split("\n"):
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                gpu.append((int(parts[0]), int(parts[1])))
    base = min((v for t, v in gpu if t < passes[0]["start"]), default=None)
    W("### Operation\n")
    W("| Model | Valid JSON | s per call: median / p95 | Real bundle s: median / p95 / max | Held by Ollama (GiB) | "
      "GPU peak above idle (GiB) | Cold load s |")
    W("|---|---|---|---|---|---|---|")
    op = {}
    for m in (A, B):
        calls = [c for run in (1, 2) for rs in by[m][run]["sets"].values() for r in rs for c in r.get("calls", [])]
        ok = sum(c.get("status") == "ok" for c in calls)
        secs = [c["seconds"] for c in calls if "seconds" in c]
        real = [r["seconds"] for run in (1, 2) for r in by[m][run]["sets"].get("real", []) if "seconds" in r]
        held = max((x.get("size_vram", 0) for run in (1, 2) for x in by[m][run].get("loaded_after", [])), default=0) / 2 ** 30
        peak = None
        if gpu and base is not None:
            vals = [v for run in (1, 2) for t, v in gpu if by[m][run]["start"] <= t <= by[m][run]["end"]]
            peak = (max(vals) - base) / 1024 if vals else None
        op[m] = {"json": ok / max(1, len(calls)), "real_median": median(real), "real_p95": p95(real), "held": held, "peak": peak}
        W(f"| {m} | {ok}/{len(calls)} | {median(secs):.1f} / {p95(secs):.1f} | {median(real):.1f} / {p95(real):.1f} / "
          f"{max(real):.1f} | {held:.1f} | {peak if peak is None else round(peak, 1)} | "
          f"{', '.join(str(by[m][r]['cold_load_s']) for r in (1, 2))} |")
    W(f"\nGPU idle before the first pass: {base} MiB.\n")

    W("### Stability between the 2 runs (kept items identical, Jaccard)\n")
    for m in (A, B):
        cells = []
        for s in ("dev", "heldout", "heldout2", "robust", "real"):
            inter = union = 0
            for r1, r2 in zip(by[m][1]["sets"].get(s, []), by[m][2]["sets"].get(s, [])):
                k1, k2 = set(r1.get("keys", [])), set(r2.get("keys", []))
                inter += len(k1 & k2)
                union += len(k1 | k2)
            cells.append(f"{s} {pct(inter, union)}")
        W(f"- {m}: " + ", ".join(cells))
    W("")

    # ---- blinded review
    if not (a.labels and a.labels.exists()):
        return
    labels = json.loads(a.labels.read_text())
    key = json.loads((a.run_dir / "review_key.json").read_text())
    sheet = {r["code"]: r for r in json.loads((a.run_dir / "review_items.json").read_text())}
    bundles = sorted({r["bundle"] for r in by[A][1]["sets"]["real"]} | {r["bundle"] for r in by[B][1]["sets"]["real"]})
    W("### Blinded review of kept items on the new real bundles (run 1)\n")
    W("| Model | Items kept | Correct | Borderline | Wrong | Wrong by kind | Serious |")
    W("|---|---|---|---|---|---|---|")
    per = {}
    for m in (A, B):
        codes = [c for c, ms in key.items() if m in ms]
        lab = Counter(labels[c] for c in codes)
        wrong = {k: v for k, v in lab.items() if k not in ("ok", "borderline")}
        serious = sum(v for k, v in lab.items() if k in SERIOUS)
        per[m] = {"prec": {b: (sum(labels[c] == "ok" for c in codes if sheet[c]["bundle"] == b),
                               sum(1 for c in codes if sheet[c]["bundle"] == b)) for b in bundles},
                  "ok": {b: sum(labels[c] == "ok" for c in codes if sheet[c]["bundle"] == b) for b in bundles},
                  "serious": serious, "n": len(codes), "correct": lab["ok"]}
        W(f"| {m} | {len(codes)} | {lab['ok']} ({pct(lab['ok'], len(codes))}) | {lab['borderline']} | {sum(wrong.values())} | "
          f"{wrong} | {serious} |")
    d, lo, hi = ratio_boot(per[A]["prec"], per[B]["prec"])
    W(f"\n- Precision, MedGemma 2 − Qwen (bootstrap over {len(bundles)} bundles): {100 * d:+.1f} points "
      f"[{100 * lo:+.1f}, {100 * hi:+.1f}]")
    c, clo, chi = count_boot(per[A]["ok"], per[B]["ok"])
    W(f"- Correct items, MedGemma 2 − Qwen: {c:+d} [{clo:+d}, {chi:+d}] (secondary)")
    W("- Items by which models kept them: " + "; ".join(f"{' + '.join(k)}: {v}"
                                                         for k, v in Counter(tuple(ms) for ms in key.values()).most_common()))
    W("")

    # ---- decision (§9)
    W("### Decision under §9\n")
    sa = safety[A] + per[A]["serious"]
    sb = safety[B] + per[B]["serious"]
    gate1 = sb <= sa
    gate2 = op[B]["json"] >= 0.99 and op[B]["real_p95"] < 60 and (op[B]["peak"] or op[B]["held"]) + 3.7 + 0.5 <= 16
    r_d, r_lo, r_hi = rec["heldout2 (primary)"]
    recall_clear_up, recall_clear = r_lo > 0, (r_lo > 0 or r_hi < 0)
    prec_not_lower, prec_clear = hi >= 0, (lo > 0 or hi < 0)
    qa = recall_clear_up and prec_not_lower
    peak_a = op[A]["peak"] or op[A]["held"]
    peak_b = op[B]["peak"] or op[B]["held"]
    qb = (not recall_clear) and (not prec_clear) and peak_b <= 0.75 * peak_a and op[B]["real_median"] <= 1.10 * op[A]["real_median"]
    W(f"1. Safety: Qwen {sa} (heldout2 {safety[A]} + review serious {per[A]['serious']}), MedGemma 2 {sb} "
      f"(heldout2 {safety[B]} + review serious {per[B]['serious']}) → {'pass' if gate1 else 'FAIL'}")
    W(f"2. Operation (MedGemma 2): valid JSON {100 * op[B]['json']:.1f}%, p95 real {op[B]['real_p95']:.1f} s, "
      f"GPU {peak_b:.1f} GiB → {'pass' if gate2 else 'FAIL'}")
    W(f"3a. Recall clearly higher: {recall_clear_up}; precision not clearly lower: {prec_not_lower} → {qa}")
    W(f"3b. Same quality: {not recall_clear and not prec_clear}; GPU ≤ 75% of Qwen's: {peak_b <= 0.75 * peak_a} "
      f"({peak_b:.1f} vs {peak_a:.1f}); median real time ≤ 110%: {op[B]['real_median'] <= 1.10 * op[A]['real_median']} "
      f"({op[B]['real_median']:.1f} vs {op[A]['real_median']:.1f} s) → {qb}")
    verdict = gate1 and gate2 and (qa or qb)
    W(f"\n**{'MedGemma 2 qualifies (switch still waits for the HAI-DEF legal read)' if verdict else 'Qwen stays'}.**")


if __name__ == "__main__":
    main()
