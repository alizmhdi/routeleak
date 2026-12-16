"""Post-hoc rigor for the contention side-channel runs.

Reads results/contention/*_activity.json (which store per-round raw TTFTs) and the
salted-fingerprint controls, and recomputes, with error bars:

  * ROC-AUC + bootstrap 95% CI for the co-resident (SHARED) and non-co-resident (FRESH)
    probes -- so the headline numbers carry uncertainty.
  * Best-threshold balanced accuracy and the implied per-probe CHANNEL CAPACITY
    C = 1 - H2(err)  bits  (binary-symmetric approximation): how many bits of the
    victim's activity leak per attacker probe.
  * The specificity gap (SHARED AUC - FRESH AUC): the part attributable to co-residency.

Self-contained (stdlib only) so it runs anywhere, including off the GPU host.

  python routeleak/analyze_contention.py results/contention/*_activity.json
"""
import glob
import json
import math
import random
import statistics
import sys


def auc(labels, scores):
    pos = [s for l, s in zip(labels, scores) if l and s is not None]
    neg = [s for l, s in zip(labels, scores) if (not l) and s is not None]
    if not pos or not neg:
        return float("nan")
    wins = sum((1.0 if p > n else 0.5 if p == n else 0.0) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def auc_ci(labels, scores, n_boot=3000, seed=0):
    rows = [(l, s) for l, s in zip(labels, scores) if s is not None]
    if len(rows) < 4:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(rows)
    boots = []
    for _ in range(n_boot):
        samp = [rows[rng.randrange(n)] for _ in range(n)]
        a = auc([l for l, _ in samp], [s for _, s in samp])
        if a == a:
            boots.append(a)
    boots.sort()
    return (round(boots[int(0.025 * len(boots))], 3),
            round(boots[int(0.975 * len(boots)) - 1], 3))


def best_bal_acc(labels, scores):
    xs = [(s, l) for s, l in zip(scores, labels) if s is not None]
    pos = sum(1 for _, l in xs if l)
    neg = len(xs) - pos
    if pos == 0 or neg == 0:
        return float("nan")
    best = 0.0
    for th, _ in sorted(xs):
        tp = sum(1 for s, l in xs if l and s >= th)
        tn = sum(1 for s, l in xs if (not l) and s < th)
        best = max(best, 0.5 * (tp / pos + tn / neg))
    return best


def h2(p):
    if p <= 0 or p >= 1:
        return 0.0
    return -p * math.log2(p) - (1 - p) * math.log2(1 - p)


def analyze(path):
    d = json.load(open(path))
    rows = d.get("rows", [])
    lab = [bool(r["active"]) for r in rows]
    sh = [r.get("shared_ms") for r in rows]
    fr = [r.get("fresh_ms") for r in rows]
    tag = d.get("summary", {}).get("tag", path)
    sh_auc, fr_auc = auc(lab, sh), auc(lab, fr)
    sh_ba = best_bal_acc(lab, sh)
    err = max(0.0, 1.0 - sh_ba) if sh_ba == sh_ba else float("nan")
    cap = round(1 - h2(err), 3) if err == err else float("nan")
    return {
        "tag": tag, "n": len(rows), "n_active": sum(lab),
        "shared_auc": round(sh_auc, 3), "shared_auc_ci95": auc_ci(lab, sh),
        "fresh_auc": round(fr_auc, 3), "fresh_auc_ci95": auc_ci(lab, fr),
        "specificity_gap": round(sh_auc - fr_auc, 3),
        "shared_bal_acc": round(sh_ba, 3) if sh_ba == sh_ba else None,
        "per_probe_capacity_bits": cap,
    }


def main():
    files = sys.argv[1:] or sorted(glob.glob("results/contention/*_activity.json"))
    out = [analyze(f) for f in files]
    w = max((len(o["tag"]) for o in out), default=10)
    print(f"{'run':{w}s} | shared AUC [95% CI]        | fresh AUC [95% CI]         "
          f"| gap  | cap(bits/probe)")
    print("-" * (w + 78))
    for o in out:
        sci, fci = o["shared_auc_ci95"], o["fresh_auc_ci95"]
        print(f"{o['tag']:{w}s} | {o['shared_auc']:.3f} [{sci[0]:.2f},{sci[1]:.2f}]"
              f"       | {o['fresh_auc']:.3f} [{fci[0]:.2f},{fci[1]:.2f}]"
              f"       | {o['specificity_gap']:+.2f} | {o['per_probe_capacity_bits']}")
    json.dump(out, open("results/contention/analysis.json", "w"), indent=1, default=str)
    print("\nwrote results/contention/analysis.json")


if __name__ == "__main__":
    main()
