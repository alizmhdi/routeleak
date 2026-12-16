#!/usr/bin/env python3
"""Exact statistics for the SGLang same-router ablation (stock vs salt-first key).

Reads results/review_ablation/{stock,scoped}_membership_s{1,2,3}.json (prefix identification,
K=10 candidates, 40 trials per seed). The two builds ran the same seeded trials (same candidates,
victim choice, salts and probe order), so trials are paired and the reduction is tested with an
exact McNemar test on the discordant pairs. Also reported: Wilson and Clopper-Pearson 95%
intervals, Fisher's exact test (what you would use if the trials were independent) and the
one-sided exact binomial test against 1/K guessing. Standard library only.

Usage: python3 scripts/ablation_stats.py [repo-root]    (default: the repository holding this file)
"""
import json
import math
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
REV = ROOT / 'results/review_ablation'


def load(label):
    return [json.loads((REV / f'{label}_membership_s{s}.json').read_text()) for s in (1, 2, 3)]


def binom_sf(k, n, p):
    """P(X >= k) for X ~ Bin(n, p), exact rational arithmetic."""
    p = Fraction(p)
    return sum(Fraction(math.comb(n, i)) * p**i * (1 - p)**(n - i) for i in range(k, n + 1))


def wilson(k, n, z=1.959963984540054):
    ph = k / n
    den = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / den
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return max(0, c - h), min(1, c + h)


def clopper_pearson(k, n, alpha=0.05):
    def bisect(pred):
        lo, hi = 0.0, 1.0
        for _ in range(200):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if pred(mid) else (lo, mid)
        return (lo + hi) / 2
    sf = lambda p: sum(math.comb(n, i) * p**i * (1 - p)**(n - i) for i in range(k, n + 1))
    cdf = lambda p: sum(math.comb(n, i) * p**i * (1 - p)**(n - i) for i in range(0, k + 1))
    lo = 0.0 if k == 0 else bisect(lambda p: sf(p) < alpha / 2)
    hi = 1.0 if k == n else bisect(lambda p: cdf(p) > alpha / 2)
    return lo, hi


def mcnemar_exact(b, c):
    """Exact McNemar: the b+c discordant pairs are Bin(b+c, 1/2) under the null."""
    n = b + c
    if n == 0:
        return Fraction(1), Fraction(1)
    one = binom_sf(max(b, c), n, Fraction(1, 2))
    return min(Fraction(1), 2 * one), one          # (two-sided, one-sided)


def fisher_exact(a, b, c, d):
    """2x2 table [[a, b], [c, d]]; returns (two-sided, one-sided for a-or-larger)."""
    r1, r2, c1, n = a + b, c + d, a + c, a + b + c + d
    pm = lambda x: Fraction(math.comb(r1, x) * math.comb(r2, c1 - x), math.comb(n, c1))
    lo, hi = max(0, c1 - r2), min(r1, c1)
    pobs = pm(a)
    return (sum(pm(x) for x in range(lo, hi + 1) if pm(x) <= pobs),
            sum(pm(x) for x in range(a, hi + 1)))


stock, scoped = load('stock'), load('scoped')
K = stock[0]['summary']['K']
chance = Fraction(1, K)

print('== design check: same seeded trials in both builds ==')
keys = ('rounds', 'candidates', 'prefix_words', 'victim_conc', 'victim_words', 'victim_max_tokens',
        'ramp', 'drain', 'probe_gap', 'seed', 'attacker_salt', 'complete', 'no_victim_load', 'noise_conc')
for s, (a, b) in enumerate(zip(stock, scoped), 1):
    same_victims = [r['victim'] for r in a['rows']] == [r['victim'] for r in b['rows']]
    same_args = all(a['args'].get(k) == b['args'].get(k) for k in keys)
    print(f' seed {s}: {len(a["rows"])}/{len(b["rows"])} trials, identical victim sequence={same_victims}, matched args={same_args}')

tot = {'both': 0, 'stock_only': 0, 'scoped_only': 0, 'neither': 0}
print('== per run ==')
for s, (a, b) in enumerate(zip(stock, scoped), 1):
    t = dict.fromkeys(tot, 0)
    for ra, rb in zip(a['rows'], b['rows']):
        assert ra['t'] == rb['t'] and ra['victim'] == rb['victim']
        key = ('both' if ra['correct'] and rb['correct'] else 'stock_only' if ra['correct']
               else 'scoped_only' if rb['correct'] else 'neither')
        t[key] += 1
        tot[key] += 1
    n = len(a['rows'])
    ks, kp = t['both'] + t['stock_only'], t['both'] + t['scoped_only']
    p2, _ = mcnemar_exact(t['stock_only'], t['scoped_only'])
    print(f' seed {s}: stock {ks}/{n}, salt-first {kp}/{n}, {t}, McNemar two-sided p={float(p2):.3g}, '
          f'binomial P(X>={kp}|{n},{float(chance)})={float(binom_sf(kp, n, chance)):.4f}')

n = sum(tot.values())
ks, kp = tot['both'] + tot['stock_only'], tot['both'] + tot['scoped_only']
print('== pooled ==')
print(f' stock {ks}/{n} = {ks / n:.4f}; salt-first {kp}/{n} = {kp / n:.4f}; paired table {tot}')
for name, k in (('stock', ks), ('salt-first', kp)):
    w, cp = wilson(k, n), clopper_pearson(k, n)
    print(f' {name}: Wilson 95% [{100 * w[0]:.2f}, {100 * w[1]:.2f}]  Clopper-Pearson 95% [{100 * cp[0]:.2f}, {100 * cp[1]:.2f}]')
p2, p1 = mcnemar_exact(tot['stock_only'], tot['scoped_only'])
print(f' exact McNemar: discordant stock-only={tot["stock_only"]}, salt-first-only={tot["scoped_only"]}; '
      f'two-sided p={float(p2):.4g}, one-sided p={float(p1):.4g}')
f2, f1 = fisher_exact(ks, n - ks, kp, n - kp)
print(f' Fisher exact (independent-trials view): two-sided p={float(f2):.4g}, one-sided p={float(f1):.4g}')
print(f' one-sided exact binomial vs {float(chance):.0%} guessing: P(X>={kp} | n={n}, p={float(chance)}) = {float(binom_sf(kp, n, chance)):.6f}'
      f'  (expected count under chance: {n * float(chance):.0f})')
kcrit = next(k for k in range(n + 1) if binom_sf(k, n, chance) <= Fraction(5, 100))
print(f' smallest count significant at alpha=0.05 (one-sided): {kcrit}/{n} = {100 * kcrit / n:.1f}%')
for ptrue in (Fraction(15, 100), Fraction(20, 100), Fraction(25, 100), Fraction(30, 100)):
    print(f'   power vs true accuracy {float(ptrue):.2f}: {float(binom_sf(kcrit, n, ptrue)):.3f}')
