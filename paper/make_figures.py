#!/usr/bin/env python3
"""Rebuild publication figures and numerical tables from saved results only.

No serving experiments are run. CIs for AUCs and their paired difference use
3,000 paired-row bootstrap draws. Binomial proportions use Wilson intervals.
The fix figure shows every recorded seed and recomputes Student t intervals
(df=4) from the five rounded seed-level rates; original JSONs are unchanged.

Figures are drawn at their final printed size for the NDSS/IEEEtran layout
(column 252 pt, text width 516 pt) and must be included without scaling, so
that 7-7.5 pt figure text stays 7-7.5 pt on paper.

Colour semantics are shared by every plot (and by the TikZ diagrams):
  ORANGE  leakage signal (SHARED probe, victim active, no salt, stock router)
  BLUE    isolation mechanism applied (distinct salts, patched router)
  GRAY    control / baseline (FRESH probe, idle, prime-only, chance)
Every pairing also differs in marker fill, marker shape, line style or hatch,
so the figures remain readable when printed in black and white.
"""
from __future__ import annotations
import hashlib
import json
import math
import os
from pathlib import Path
os.environ.setdefault('MPLCONFIGDIR', '/tmp/replicascope-mpl')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
OUT = HERE / 'figures'
GEN = HERE / 'generated'
CONT = ROOT / 'results/contention'
OUT.mkdir(exist_ok=True)
GEN.mkdir(exist_ok=True)

# Palette: first three slots of a CVD-validated categorical palette
# (all-pairs CVD dE >= 9.2), plus neutral ink. Mirrored in stala/main.tex.
ORANGE, BLUE, AQUA = '#eb6834', '#2a78d6', '#1baf7a'
GRAY = '#77766f'          # control marks
INK, INK2, MUTED = '#1d1d1b', '#52514e', '#898781'
GRID, AXIS = '#e4e3dd', '#b5b4ab'
SHADE = '#f3f1ec'         # victim-active rounds
COL_IN, TEXT_IN = 250 / 72, 513 / 72  # 2-3 pt under column/text width
SOURCES = {}
plt.rcParams.update({
    'font.family': 'Arial', 'font.size': 7.5,
    'axes.labelsize': 7.5, 'axes.titlesize': 7.5, 'axes.titleweight': 'bold',
    'axes.titlelocation': 'left', 'axes.titlepad': 4,
    'xtick.labelsize': 7, 'ytick.labelsize': 7, 'legend.fontsize': 7,
    'axes.spines.top': False, 'axes.spines.right': False,
    'axes.linewidth': .6, 'axes.edgecolor': AXIS,
    'xtick.color': INK2, 'ytick.color': INK2, 'xtick.labelcolor': INK, 'ytick.labelcolor': INK,
    'xtick.major.width': .6, 'ytick.major.width': .6,
    'xtick.major.size': 2.5, 'ytick.major.size': 2.5,
    'text.color': INK, 'axes.labelcolor': INK,
    'lines.linewidth': 1.2, 'lines.markersize': 4, 'hatch.linewidth': .5,
    'legend.frameon': False, 'legend.handlelength': 1.6, 'legend.columnspacing': 1.1,
    'legend.handletextpad': .4, 'legend.borderaxespad': .2,
    'mathtext.fontset': 'custom', 'mathtext.rm': 'Arial', 'mathtext.it': 'Arial:italic',
    'mathtext.bf': 'Arial:bold',
    'pdf.fonttype': 42, 'ps.fonttype': 42,
    'figure.facecolor': 'white', 'axes.facecolor': 'white', 'savefig.facecolor': 'white',
    'figure.constrained_layout.h_pad': .02, 'figure.constrained_layout.w_pad': .02,
})


def read(path):
    SOURCES[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return json.loads(path.read_text())


def save(fig, name):
    # Fixed figure size (no tight bbox): the PDF is exactly the printed size.
    fig.savefig(OUT / (name + '.pdf'))
    fig.savefig(OUT / (name + '.png'), dpi=300)
    plt.close(fig)
    print('wrote', name)


def grid(ax, axis='y'):
    ax.grid(axis=axis, color=GRID, linewidth=.5)
    ax.set_axisbelow(True)


def auc(labels, scores):
    p = scores[labels]; n = scores[~labels]
    if not len(p) or not len(n): return float('nan')
    d = p[:, None] - n[None, :]
    return float(np.mean((d > 0) + .5 * (d == 0)))


def activity_stats(data):
    rows = data['rows']
    assert all(r['shared_ms'] is not None and r['fresh_ms'] is not None for r in rows)
    lab = np.array([r['active'] for r in rows], dtype=bool)
    sh = np.array([r['shared_ms'] for r in rows]); fr = np.array([r['fresh_ms'] for r in rows])
    a, b = auc(lab, sh), auc(lab, fr)
    s = data['summary']
    assert abs(a - s['shared_auc']) <= .00051
    assert abs(b - s['fresh_auc']) <= .00051
    rng = np.random.default_rng(20261115)
    boots = []
    for _ in range(3000):
        idx = rng.integers(0, len(rows), len(rows)); ll = lab[idx]
        if ll.all() or not ll.any(): continue
        aa, bb = auc(ll, sh[idx]), auc(ll, fr[idx])
        boots.append((aa, bb, aa - bb))
    ci = np.quantile(boots, [.025, .975], axis=0)
    return {'n': len(rows), 'n_active': int(lab.sum()), 'shared': a, 'fresh': b, 'gap': a - b,
            'shared_ci': ci[:, 0].tolist(), 'fresh_ci': ci[:, 1].tolist(), 'gap_ci': ci[:, 2].tolist(),
            'shared_active_median': float(np.median(sh[lab])),
            'shared_idle_median': float(np.median(sh[~lab])),
            'fresh_active_median': float(np.median(fr[lab])),
            'fresh_idle_median': float(np.median(fr[~lab]))}


def pct(k, n):
    """Accuracy label as a percentage: 2/40 -> '5%', 1/40 -> '2.5%'."""
    return f'{100 * k / n:.3g}%'


def wilson(k, n):
    z = 1.959963984540054; p = k / n; den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0, mid - h), min(1, mid + h)


def err(v, ci):
    """Asymmetric error-bar array from values and [lo, hi] intervals."""
    v = np.asarray(v, float); ci = np.asarray(ci, float).reshape(-1, 2)
    return np.maximum(0, np.array([v - ci[:, 0], ci[:, 1] - v]))


configs = [('sglang', 'cache_aware', 'SGLang / cache-aware'),
           ('sglang', 'round_robin', 'SGLang / round-robin'),
           ('vllm', 'cache_aware', 'vLLM / cache-aware'),
           ('vllm', 'round_robin', 'vLLM / round-robin')]
act = [read(CONT / f'{r}_{p}_activity.json') for r, p, _ in configs]
stats = [activity_stats(d) for d in act]
noise = []
for r in ['sglang', 'vllm']:
    noise.append({'router': r, **activity_stats(read(CONT / f'{r}_cache_aware_noise.json'))})

# ---------------------------------------------------------------------------
# Fig. 1 (right half): what the attacker observes on SGLang cache-aware routing
# with distinct salts. Raw per-round probe latencies in true round order.
rows = act[0]['rows']
t = np.array([r['t'] for r in rows]); on = np.array([r['active'] for r in rows])
sh = np.array([r['shared_ms'] for r in rows]); fr = np.array([r['fresh_ms'] for r in rows])
assert sh[on].min() > sh[~on].max()          # complete separation stated in the text
fig, ax = plt.subplots(figsize=(.405 * TEXT_IN, 1.56), layout='constrained')
start = None
for i, a in enumerate(list(on) + [False]):   # merge contiguous active rounds into bands
    if a and start is None: start = i
    if not a and start is not None:
        ax.axvspan(start - .5, i - .5, color=SHADE, lw=0, zorder=0); start = None
ax.plot(t, fr, ls='', color=GRAY, marker='s', ms=2.5, mfc='white', mew=.6, zorder=2)
ax.plot(t, sh, ls='', color=ORANGE, marker='o', ms=3.0, mec='white', mew=.3, zorder=3)
ax.set(xlim=(-.8, len(t) - .2), ylim=(0, 158), xlabel='Probe round (randomized victim schedule)',
       ylabel='Probe latency (ms)', yticks=[0, 50, 100, 150])
ax.tick_params(axis='x', length=0)
ax.set_xticks([0, 10, 20, 30, 40, 50])
ax.spines['bottom'].set_visible(False)
md_on, md_off = np.median(sh[on]), np.median(sh[~on])
ax.legend(handles=[Line2D([], [], ls='', color=ORANGE, marker='o', ms=3.2, label="SHARED probe (victim's prefix $P$)"),
                   Line2D([], [], ls='', color=GRAY, marker='s', ms=2.8, mfc='white', label='FRESH probe (new prefix)')],
          loc='center left', bbox_to_anchor=(.0, .47), ncol=1, fontsize=6.4, handlelength=1.0,
          labelspacing=.25, frameon=True, framealpha=1, edgecolor='white', borderpad=.15)
ax.annotate(f'active median {md_on:.0f} ms', xy=(len(t) - .2, md_on), xytext=(-1, 15), textcoords='offset points',
            ha='right', va='bottom', fontsize=6.4, color=INK2)
ax.annotate(f'idle median {md_off:.0f} ms', xy=(len(t) - .2, md_off), xytext=(-1, 11),
            textcoords='offset points', ha='right', va='bottom', fontsize=6.4, color=INK2)
save(fig, 'fig_teaser_trace')

# ---------------------------------------------------------------------------
# Identification: cache-content oracle (salt on/off), contention oracle, and
# per-trial victim-vs-other latencies behind the arg-max rule.
p = ROOT / 'results/real_attack.jsonl'
SOURCES[str(p.relative_to(ROOT))] = hashlib.sha256(p.read_bytes()).hexdigest()
base = {d['tag']: d for d in map(json.loads, p.read_text().splitlines())}
fp = {}
for salted in (False, True):
    for r, pol, _ in configs:
        tag = f'{"sglang-router-0.3.2" if r == "sglang" else "vllm-router-0.1.17"}-{pol}'
        d = read(CONT / f'{r}_{pol}_salted_fingerprint.json') if salted else base[tag]
        assert d['K'] == 12
        n = d['trials']; k = round(d['top1_accuracy'] * n)
        fp[(salted, r, pol)] = (k, n)
member, member_rows = [], {}
for r in ['sglang', 'vllm']:
    for ctrl in (False, True):
        d = read(CONT / f'{r}_cache_aware_membership{"_control" if ctrl else ""}.json')
        n = len(d['rows']); k = sum(t_['correct'] for t_ in d['rows']); v = k / n; ci = wilson(k, n)
        assert abs(v - d['summary']['top1_accuracy']) < .00051
        member.append({'router': r, 'control': ctrl, 'correct': k, 'n': n, 'accuracy': v, 'ci': ci})
        if not ctrl: member_rows[r] = d['rows']

fig, (ax, bx, cx) = plt.subplots(1, 3, figsize=(TEXT_IN, 1.66), layout='constrained',
                                 gridspec_kw={'width_ratios': [1.42, .82, 1.06]})
x = np.arange(4); w = .36
for off, salted, fc, ec, hatch, label in [(-w / 2 - .01, False, ORANGE, ORANGE, None, 'No salt'),
                                          (w / 2 + .01, True, 'white', BLUE, '//////', 'Distinct salts')]:
    ks = [fp[(salted, r, pol)] for r, pol, _ in configs]
    v = np.array([k / n for k, n in ks]); ci = np.array([wilson(k, n) for k, n in ks])
    ax.bar(x + off, v, w, color=fc, edgecolor=ec, hatch=hatch, lw=.7, label=label, zorder=2)
    ax.errorbar(x + off, v, yerr=err(v, ci), fmt='none', ecolor=INK, elinewidth=.6, capsize=1.6, zorder=3)
    for xi, (k, n), hi in zip(x + off, ks, ci[:, 1]):
        ax.text(xi, hi + .025, pct(k, n), ha='center', va='bottom', fontsize=5.6, color=INK2)
ax.axhline(1 / 12, color=INK2, ls=(0, (1, 1.5)), lw=.8, zorder=4)
ax.set(xticks=x, xticklabels=['SGLang\ncache-aware', 'SGLang\nround-robin', 'vLLM\ncache-aware', 'vLLM\nround-robin'],
       ylabel='Top-1 accuracy', ylim=(0, 1.36), yticks=[0, .25, .5, .75, 1], xlim=(-.55, 3.65))
ax.set_yticklabels(['0', '25%', '50%', '75%', '100%'])
ax.tick_params(axis='x', length=0)
ax.legend(loc='upper center', bbox_to_anchor=(.5, 1.03), ncol=2, fontsize=6.4)
ax.set_title('(a) Cache-hit oracle: arg min, $K$=12')
grid(ax)

x2 = np.arange(2)
for off, ctrl, fc, ec, hatch, label in [(-w / 2 - .01, False, ORANGE, ORANGE, None, 'Victim load'),
                                        (w / 2 + .01, True, 'white', GRAY, '//////', 'Prime only')]:
    ms = [m for m in member if m['control'] == ctrl]
    v = np.array([m['accuracy'] for m in ms]); ci = np.array([m['ci'] for m in ms])
    bx.bar(x2 + off, v, w, color=fc, edgecolor=ec, hatch=hatch, lw=.7, label=label, zorder=2)
    bx.errorbar(x2 + off, v, yerr=err(v, ci), fmt='none', ecolor=INK, elinewidth=.6, capsize=1.6, zorder=3)
    for xi, m in zip(x2 + off, ms):
        bx.text(xi, m['ci'][1] + .03, pct(m['correct'], m['n']), ha='center', va='bottom', fontsize=6, color=INK2)
bx.axhline(.1, color=INK2, ls=(0, (1, 1.5)), lw=.8, zorder=4)
bx.set(xticks=x2, xticklabels=['SGLang\ncache-aware', 'vLLM\ncache-aware'], ylim=(0, 1.36),
       yticks=[0, .25, .5, .75, 1], xlim=(-.6, 1.65))
bx.set_yticklabels([])
bx.tick_params(axis='x', length=0)
bx.legend(loc='upper center', bbox_to_anchor=(.5, 1.03), ncol=2, fontsize=6.4, columnspacing=.7, handlelength=1.2)
bx.set_title('(b) Contention oracle: arg max, $K$=10')
grid(bx)

for gx, r, name in [(0, 'sglang', 'SGLang'), (2.35, 'vllm', 'vLLM')]:
    rr = member_rows[r]
    for t_ in sorted(rr, key=lambda q: q['correct']):
        c = ORANGE if t_['correct'] else GRAY
        cx.plot([gx, gx + 1], [t_['others_med_ms'], t_['victim_ms']], color=c, lw=.55,
                alpha=.75 if t_['correct'] else .55, zorder=2 + t_['correct'])
    vm = np.median([t_['victim_ms'] for t_ in rr]); om = np.median([t_['others_med_ms'] for t_ in rr])
    cx.plot([gx, gx + 1], [om, vm], color=INK, lw=1.1, marker='o', ms=3.4, mfc='white', mew=.9, zorder=5)
    k = sum(t_['correct'] for t_ in rr)
    cx.text(gx + .5, 158, f'{name}: {pct(k, len(rr))}', ha='center', va='top', fontsize=6.6, fontweight='bold')
cx.set(xticks=[0, 1, 2.35, 3.35], xticklabels=['other\ncandidates', "victim's\ncandidate"] * 2,
       ylabel='Probe latency (ms)', ylim=(0, 160), xlim=(-.3, 3.65), yticks=[0, 50, 100, 150])
cx.tick_params(axis='x', length=0)
cx.legend(handles=[Line2D([], [], color=ORANGE, lw=.9, label='trial correct'),
                   Line2D([], [], color=GRAY, lw=.9, label='trial wrong'),
                   Line2D([], [], color=INK, lw=1.1, marker='o', ms=3, mfc='white', label='median')],
          loc='center', bbox_to_anchor=(.5, .52), ncol=1, fontsize=6.2, handlelength=1.3)
cx.set_title('(c) Per-trial latencies behind (b)')
grid(cx)
save(fig, 'fig_identification')

# ---------------------------------------------------------------------------
# Activity: dumbbell of SHARED vs FRESH AUC, with paired selectivity delta.
rows6 = [('SGLang / cache-aware', stats[0]), ('vLLM / cache-aware', stats[2]),
         ('SGLang / round-robin', stats[1]), ('vLLM / round-robin', stats[3]),
         ('SGLang / cache-aware', noise[0]), ('vLLM / cache-aware', noise[1])]
fig = plt.figure(figsize=(COL_IN, 2.05))
ax = fig.add_axes([.315, .175, .405, .72])   # explicit: reserve the right margin for the delta column
tcol = ax.get_yaxis_transform()              # x in axes units, y in data units
ys = np.array([6.6, 5.6, 4.6, 3.6, 1.6, .6])
for y, (lab, s) in zip(ys, rows6):
    ax.plot([s['fresh'], s['shared']], [y, y], color=AXIS, lw=2.2, solid_capstyle='round', zorder=1)
    ax.errorbar(s['fresh'], y - .17, xerr=err([s['fresh']], [s['fresh_ci']]), fmt='o', ms=4.2,
                mfc='white', mec=GRAY, mew=.9, ecolor=GRAY, elinewidth=.6, capsize=1.4, zorder=3)
    ax.errorbar(s['shared'], y + .17, xerr=err([s['shared']], [s['shared_ci']]), fmt='o', ms=4.2,
                color=ORANGE, mec='white', mew=.4, ecolor=ORANGE, elinewidth=.6, capsize=1.4, zorder=4)
    g, (lo, hi) = s['gap'], s['gap_ci']
    ax.text(1.05, y, f'{g:+.2f}', ha='left', va='center', fontsize=6.8, transform=tcol, clip_on=False,
            fontweight='bold' if lo > 0 else 'normal')
    ci_txt = f'[{lo:.2f}, {hi:.2f}]'.replace('-', '\u2212')
    ax.text(1.29, y, ci_txt, ha='left', va='center', fontsize=6.2, color=INK2, transform=tcol, clip_on=False)
ax.axvline(.5, color=INK2, ls=(0, (1, 1.5)), lw=.8, zorder=0)
ax.set(yticks=ys, yticklabels=[r[0] for r in rows6], xlim=(.3, 1.05), ylim=(0, 8.2),
       xticks=[.3, .5, .7, .9, 1.0], xlabel='Activity ROC-AUC (95% bootstrap CI)')
ax.set_xticklabels(['.3', '.5', '.7', '.9', '1'])
ax.tick_params(axis='y', length=0)
ax.text(1.05, 7.45, 'Δ', fontsize=6.8, fontweight='bold', ha='left', va='center', transform=tcol)
ax.text(1.29, 7.45, '95% CI', fontsize=6.4, color=INK2, ha='left', va='center', transform=tcol)
for y, txt in [(7.45, '8 victim workers'), (2.45, '+ 4 background workers')]:
    ax.text(.3, y, txt, fontsize=6.6, color=INK2, style='italic', ha='left', va='center')
ax.legend(handles=[Line2D([], [], ls='', marker='o', ms=4.2, color=ORANGE, label='SHARED probe'),
                   Line2D([], [], ls='', marker='o', ms=4.2, mfc='white', mec=GRAY, mew=.9, label='FRESH probe')],
          loc='lower left', bbox_to_anchor=(-.02, 1.0), ncol=2, fontsize=6.8)
ax.spines['left'].set_visible(False)
grid(ax, 'x')
save(fig, 'fig_activity')

# ---------------------------------------------------------------------------
# Sensitivity: per router, AUC of both probes and median SHARED latency vs
# victim concurrency. Faceting by router keeps one colour meaning per mark.
sens = []
for r in ['sglang', 'vllm']:
    ss = [activity_stats(read(CONT / f'{r}_cache_aware_sens_vc{c}.json')) for c in [1, 2, 4, 8]]
    sens.append({'router': r, 'runs': ss})
fig, axs = plt.subplots(1, 4, figsize=(TEXT_IN, 1.5), layout='constrained')
W = [1, 2, 4, 8]
for j, (sr, name) in enumerate(zip(sens, ['SGLang', 'vLLM'])):
    ss = sr['runs']; a1, a2 = axs[2 * j], axs[2 * j + 1]
    for key, col, mfc, ls in [('fresh', GRAY, 'white', (0, (3, 1.5))), ('shared', ORANGE, ORANGE, '-')]:
        v = np.array([s[key] for s in ss]); ci = np.array([s[key + '_ci'] for s in ss])
        a1.errorbar(W, v, yerr=err(v, ci), color=col, marker='o', ms=3.6, mfc=mfc, mec=col, mew=.9,
                    ls=ls, lw=1, elinewidth=.6, capsize=1.4, label=key.upper(), zorder=3 if key == 'shared' else 2)
    a1.axhline(.5, color=INK2, ls=(0, (1, 1.5)), lw=.8)
    a1.set(xscale='log', xticks=W, xticklabels=W, ylim=(0, 1.06), yticks=[.25, .5, .75, 1],
           xlabel='Victim workers', xlim=(.8, 10))
    a1.set_yticklabels(['.25', '.50', '.75', '1'])
    a1.minorticks_off()
    a1.set_ylabel('Activity AUC' if j == 0 else '')
    a1.set_title(f'({"ac"[j]}) {name}: AUC')
    a1.legend(loc='lower right', fontsize=6.2, ncol=2, columnspacing=.6, handlelength=1.6, borderaxespad=0)
    for key, col, mfc, ls, lab in [('shared_idle_median', GRAY, 'white', (0, (3, 1.5)), 'idle'),
                                   ('shared_active_median', ORANGE, ORANGE, '-', 'victim active')]:
        a2.plot(W, [s[key] for s in ss], color=col, marker='o', ms=3.6, mfc=mfc, mec=col, mew=.9, ls=ls, lw=1,
                label=lab)
    a2.set(xscale='log', xticks=W, xticklabels=W, ylim=(0, 145), yticks=[0, 40, 80, 120],
           xlabel='Victim workers', xlim=(.8, 10))
    a2.minorticks_off()
    a2.set_ylabel('SHARED median (ms)')
    a2.set_title(f'({"bd"[j]}) {name}: latency')
    a2.legend(loc='upper left', fontsize=6.4)
    for a in (a1, a2): grid(a)
save(fig, 'fig_sensitivity')

# ---------------------------------------------------------------------------
# Fix validation: five seeds with recomputed t intervals (df=4).
stock = read(ROOT / 'results/fix/STOCK.json'); patch = read(ROOT / 'results/fix/PATCHED.json')
fields = ['none', 'image', 'chat_template_kwargs', 'lora_path', 'extra_key', 'salt']
names = ['Identical request', 'Image content', 'Template kwargs', 'LoRA adapter', 'Extra key', 'Cache salt']
fix_stats = {}
for tag, d in [('stock', stock), ('patched', patch)]:
    fix_stats[tag] = {}
    for field in fields:
        seedvals = np.array(d['fields'][field]['per_seed'])
        mean = float(np.mean(seedvals))
        half = 2.7764451051977987 * float(np.std(seedvals, ddof=1)) / math.sqrt(len(seedvals))
        fix_stats[tag][field] = {'mean': mean, 'ci': [mean - half, mean + half],
                                 'n_seeds': len(seedvals), 'method': '95% Student t, df=4'}
fig, ax = plt.subplots(figsize=(COL_IN, 1.86), layout='constrained')
ys = np.array([6.2, 4.9, 3.9, 2.6, 1.6, .6])
ax.axhspan(3.3, 5.5, color=SHADE, lw=0, zorder=0)
for off, tag, d, col, mk, mfc, label in [(.16, 'stock', stock, ORANGE, 's', ORANGE, 'Stock SMG'),
                                         (-.16, 'patched', patch, BLUE, 'o', 'white', 'Patched SMG')]:
    for y, f in zip(ys, fields):
        sv = d['fields'][f]['per_seed']
        ax.scatter(sv, y + off + np.linspace(-.06, .06, len(sv)), s=5, marker='|', color=col, lw=.6,
                   alpha=.8, zorder=2)
        st = fix_stats[tag][f]
        ax.errorbar(st['mean'], y + off, xerr=err([st['mean']], [st['ci']]), fmt=mk, ms=4, color=col, mfc=mfc,
                    mec=col, mew=.9, elinewidth=.7, capsize=1.6, zorder=3, label=label if f == 'none' else None)
for f, y in [('image', 4.9), ('chat_template_kwargs', 3.9)]:
    m = fix_stats['patched'][f]['mean']
    ax.annotate(f'{m:.3f}', xy=(fix_stats['patched'][f]['ci'][1], y - .16), xytext=(3, 0),
                textcoords='offset points', ha='left', va='center', fontsize=6.4, color=BLUE)
ax.axvline(.5, color=INK2, ls=(0, (1, 1.5)), lw=.8, zorder=1)
ax.text(.505, 7.05, 'uniform 0.5', fontsize=6.2, color=INK2, ha='left', va='center')
ax.text(.305, 4.4, 'fields added\nby the patch', fontsize=6.2, color=INK2, ha='left', va='center', style='italic')
ax.set(yticks=ys, yticklabels=names, xlim=(.3, 1.07), ylim=(0, 7.4), xticks=[.3, .4, .5, .6, .7, .8, .9, 1],
       xlabel='Victim/probe co-location rate')
ax.set_xticklabels(['.3', '.4', '.5', '.6', '.7', '.8', '.9', '1'])
ax.tick_params(axis='y', length=0)
ax.spines['left'].set_visible(False)
ax.legend(loc='lower left', bbox_to_anchor=(-.02, 1.0), ncol=2, fontsize=6.8)
grid(ax, 'x')
save(fig, 'fig_fix')

# ---------------------------------------------------------------------------
# Cross-router affinity audit over recording backends (results/affinity): five seeds
# x 60 prefix pairs per field, fresh prefixes per measurement, same t interval as above.
AFF = ROOT / 'results/affinity'
aff_routers = [('sglang', 'SGLang 0.3.2', 'cache', 'round', 'round-robin'),
               ('aibrix', 'AIBrix 0.8.0', 'prefix', 'random', 'random'),
               ('ray', 'Ray Serve 2.52', 'prefix', 'default', 'power of two')]
aff_rows = [('none', 'chat', 'Identical request'), ('salt', 'completions', 'Cache salt'),
            ('image', 'chat', 'Image content'), ('chat_template_kwargs', 'chat', 'Template kwargs')]


def t_interval(vals):
    v = np.array(vals, dtype=float)
    assert len(v) == 5, 'the df=4 critical value assumes five seeds'
    m = float(v.mean())
    half = 2.7764451051977987 * float(v.std(ddof=1)) / math.sqrt(len(v))
    return m, [m - half, m + half]


aff_stats = {}
for key, _, affine, control, _ in aff_routers:
    aff_stats[key] = {}
    for pol in (affine, control):
        aff_stats[key][pol] = {}
        for ep in ('chat', 'completions'):
            d = read(AFF / f'{key}_{pol}_{ep}.json')
            assert d['fresh_per_field'] and d['shuffle_probes'] and d['seeds'] == 5 and d['prefixes'] == 60
            for field, r in d['fields'].items():
                m, ci = t_interval(r['per_seed'])
                aff_stats[key][pol][f'{field}/{ep}'] = {
                    'mean': m, 'ci': ci, 'per_seed': r['per_seed'],
                    'baseline': r['mean_baseline'], 'method': '95% Student t, df=4'}

# Replication of the SMG study under the audit protocol (fresh prefixes, random
# probe order); the original results/fix/ stays the primary figure.
fix_v2 = {}
for tag in ('STOCK', 'PATCHED'):
    d = read(ROOT / f'results/fix_v2/{tag}.json')
    assert d['fresh_per_field'] and d['shuffle_probes'] and d['seeds'] == 5
    fix_v2[tag.lower()] = {f: dict(zip(('mean', 'ci'), t_interval(r['per_seed'])))
                           for f, r in d['fields'].items()}

# Ray fallback diagnostic: how often did every probe of a measurement land on one
# replica (the load-balancing fallback), with and without a 15 s pause after priming?
ray_diag = {}
for name in ('nosettle', 'settle15'):
    d = read(AFF / f'ray_diag_{name}.json')
    ray_diag[name] = {'settle_s': d['settle_s']}
    for field, r in d['fields'].items():
        one = [len(ps) == 1 for ps in r['probe_replica_spread']]
        ray_diag[name][field] = {'measurements': len(one), 'all_probes_one_replica': sum(one),
                                 'per_seed': r['per_seed']}
for key, _, affine, _, _ in aff_routers:
    for ep in ('chat', 'completions'):
        d = read(AFF / f'{key}_{affine}_{ep}.json')
        for field, r in d['fields'].items():
            aff_stats[key][affine][f'{field}/{ep}']['all_probes_one_replica'] = sum(
                len(ps) == 1 for ps in r.get('probe_replica_spread', []) if ps)

fig, axs = plt.subplots(1, 3, figsize=(COL_IN, 1.62), sharey=True, layout='constrained')
ys = np.array([3.0, 2.0, 1.0, 0.0])
for ax, (key, title, affine, control, cname) in zip(axs, aff_routers):
    for off, pol, col, mk, mfc, label in [(.15, affine, ORANGE, 's', ORANGE, 'prefix-affine policy'),
                                          (-.15, control, GRAY, 'o', 'white', 'non-affine control')]:
        for y, (field, ep, _) in zip(ys, aff_rows):
            st = aff_stats[key][pol][f'{field}/{ep}']
            sv = st['per_seed']
            ax.scatter(sv, y + off + np.linspace(-.05, .05, len(sv)), s=5, marker='|', color=col,
                       lw=.6, alpha=.8, zorder=2)
            ax.errorbar(st['mean'], y + off, xerr=err([st['mean']], [st['ci']]), fmt=mk, ms=3.6,
                        color=col, mfc=mfc, mec=col, mew=.9, elinewidth=.7, capsize=1.4, zorder=3,
                        label=label if (key == 'sglang' and field == 'none') else None)
    ax.axvline(.5, color=INK2, ls=(0, (1, 1.5)), lw=.8, zorder=1)
    ax.set_title(title, fontsize=7)
    ax.set(xlim=(.25, 1.08), ylim=(-.55, 3.55), xticks=[.5, 1])
    ax.set_xticklabels(['.5', '1'])
    ax.tick_params(axis='y', length=0)
    ax.spines['left'].set_visible(False)
    ax.text(.98, -.47, cname, fontsize=5.8, color=MUTED, ha='right', va='bottom',
            transform=ax.get_yaxis_transform())
    grid(ax, 'x')
axs[0].set(yticks=ys, yticklabels=[r[2] for r in aff_rows])
fig.supxlabel('Victim/probe co-location rate', fontsize=7)
fig.legend(loc='outside upper center', ncol=2, fontsize=6.6)
save(fig, 'fig_affinity')

# ---------------------------------------------------------------------------
# Machine-readable provenance; paper numbers derive from the same computations.
covert = read(CONT / 'sglang_cache_aware_covert.json')['summary']
# Review follow-ups (2026-11-23): same-router salt-scoping ablation, fixed attacker salt,
# full-completion timing, and Ray Serve timing. Three independent runs (seeds 1-3) per
# configuration, distinct salts, /v1/completions. AUCs and Delta are recomputed from raw
# rounds; identification pools the trials of all runs with a Wilson interval.
REV = ROOT / 'results/review_ablation'
RAY = ROOT / 'results/review_ray'
review_configs = [  # key, directory, file label, table label
    ('sglang_text', REV, 'stock', r'SGLang, text key'),
    ('sglang_scoped', REV, 'scoped', r'\quad salt-first key'),
    ('sglang_fixedsalt', REV, 'fixedsalt', r'\quad fixed attacker salt'),
    ('sglang_complete', REV, 'complete', r'\quad full generations'),
    ('ray_prefix', RAY, 'prefix', r'Ray Serve, prefix'),
    ('ray_pow2', RAY, 'default', r'\quad power of two'),
]
review = {}
rows_tex = []
for key, base, label, tex in review_configs:
    runs = []
    for seed in (1, 2, 3):
        act = activity_stats(read(base / f'{label}_activity_s{seed}.json'))
        mem = read(base / f'{label}_membership_s{seed}.json')
        k = sum(t_['correct'] for t_ in mem['rows']); n = len(mem['rows'])
        assert n == 40 and mem['summary']['top1_accuracy'] == round(k / n, 3)
        runs.append({'seed': seed, **{f'act_{x}': act[x] for x in ('shared', 'fresh', 'gap', 'gap_ci',
                     'shared_active_median', 'shared_idle_median', 'fresh_idle_median')},
                     'id_correct': k, 'id_trials': n,
                     'victim_med_ms': mem['summary']['victim_med_ms'],
                     'others_med_ms': mem['summary']['others_med_ms']})
    K = sum(r['id_correct'] for r in runs); N = sum(r['id_trials'] for r in runs)
    gaps = [r['act_gap'] for r in runs]
    review[key] = {'runs': runs,
                   'shared_mean': float(np.mean([r['act_shared'] for r in runs])),
                   'fresh_mean': float(np.mean([r['act_fresh'] for r in runs])),
                   'gap_mean': float(np.mean(gaps)), 'gap_range': [min(gaps), max(gaps)],
                   'gap_ci_excludes_zero': [r['act_gap_ci'][0] > 0 for r in runs],
                   'id_correct': K, 'id_trials': N, 'id_acc': K / N, 'id_wilson': list(wilson(K, N))}
    st = review[key]; lo, hi = st['id_wilson']
    rows_tex.append(f"{tex} & {st['shared_mean']:.2f} & {st['fresh_mean']:.2f} & "
                    f"${st['gap_mean']:+.2f}$ {{\\scriptsize[{min(gaps):+.2f}, {max(gaps):+.2f}]}} & "
                    f"{100 * st['id_acc']:.0f}\\% {{\\scriptsize[{100 * lo:.0f}, {100 * hi:.0f}]}} \\\\")
    if key == 'sglang_complete': rows_tex.append(r'\addlinespace')
for v in ('stock', 'scoped'):
    d = read(REV / f'placement_{v}.json')
    assert d['fresh_per_field'] and d['shuffle_probes'] and d['seeds'] == 5
    review[f'placement_{v}'] = {f: dict(zip(('mean', 'ci'), t_interval(r['per_seed'])))
                                for f, r in d['fields'].items()}
    review[f'salt_forwarding_{v}'] = {e: r['salt_preserved']
                                      for e, r in read(REV / f'salt_forwarding_{v}.json')['endpoints'].items()}
rf = read(RAY / 'prefix_salted_fingerprint.json')
k = round(rf['top1_accuracy'] * rf['trials'])
review['ray_salted_cache_hit'] = {'correct': k, 'trials': rf['trials'], 'K': rf['K'], 'acc': k / rf['trials'],
                                  'wilson': list(wilson(k, rf['trials'])),
                                  'victim_med_ms': rf['victim_warm_med_ms'], 'other_med_ms': rf['other_cold_med_ms']}
(GEN / 'review_rows.tex').write_text('\n'.join(rows_tex) + '\n')

# ---------------------------------------------------------------------------
# End-to-end timing behind all five routers (results/timing, scripts/run_timing_battery.sh):
# three independent runs (seeds 1-3) per router and policy, distinct salts,
# /v1/completions, attacker-side latency only. AUCs are recomputed from raw rounds;
# accuracies pool the runs' trials with a Wilson interval. SGLang cache-aware activity and
# identification runs are the review-ablation stock runs (same settings); Ray Serve's are
# results/review_ray. PARTIAL=1 skips missing files (progress checks only).
TIM = ROOT / 'results/timing'
PARTIAL = os.environ.get('PARTIAL') == '1'
SEEDS = (1, 2, 3)
tim_routers = [  # key, table name, prefix-affine policy, non-affine control, control label
    ('sglang', 'SGLang', 'cache_aware', 'round_robin', 'round-robin'),
    ('aibrix', 'AIBrix', 'prefix-cache', 'random', 'random'),
    ('ray', 'Ray Serve', 'prefix', 'default', 'power of two'),
    ('vllm', 'vLLM router', 'cache_aware', 'round_robin', 'round-robin'),
    ('smg', 'SMG', 'cache_aware', 'round_robin', 'round-robin')]


def acc_file(path, variant=False):
    d = read(path)
    if 'rows' in d:
        k = sum(t_['correct'] for t_ in d['rows']); n = len(d['rows'])
        assert d['summary']['top1_accuracy'] == round(k / n, 3)
        assert variant or (d['args']['attacker_salt'] == '' and not d['args']['complete'])
    else:
        n = d['trials']; k = round(d['top1_accuracy'] * n)
        assert abs(k / n - d['top1_accuracy']) < .0006
    return k, n


def pooled(ks):
    K = sum(k for k, _ in ks); N = sum(n for _, n in ks)
    return {'per_run': [k for k, _ in ks], 'trials_per_run': [n for _, n in ks],
            'correct': K, 'trials': N, 'acc': K / N, 'wilson': list(wilson(K, N))}


def act_runs(paths, rounds, variant=False):
    out = []
    for p_ in paths:
        d = read(p_)
        assert d['args']['rounds'] == rounds
        assert variant or (d['args']['attacker_salt'] == '' and not d['args']['complete'])
        out.append({**activity_stats(d), 'victim_conc': d['args']['victim_conc'],
                    'noise_conc': d['args']['noise_conc']})
    return out


def act_summary(runs):
    g = [r['gap'] for r in runs]
    sh = [r['shared_active_median'] - r['shared_idle_median'] for r in runs]
    fr = [r['fresh_active_median'] - r['fresh_idle_median'] for r in runs]
    return {'runs': runs, 'shared_mean': float(np.mean([r['shared'] for r in runs])),
            'fresh_mean': float(np.mean([r['fresh'] for r in runs])),
            'gap_mean': float(np.mean(g)), 'gap_range': [min(g), max(g)],
            'gap_ci_excludes_zero': [r['gap_ci'][0] > 0 for r in runs],
            'shared_shift_ms': float(np.mean(sh)), 'fresh_shift_ms': float(np.mean(fr)),
            'shared_shift_runs': sh, 'fresh_shift_runs': fr}


def files(pattern):
    ps = [TIM / pattern.format(s=s) for s in SEEDS]
    return [p_ for p_ in ps if p_.exists()] if PARTIAL else ps


timing = {}
for key, name, aff, ctl, _ in tim_routers:
    timing[key] = {}
    for pol in (aff, ctl):
        b = f'{key}_{pol}'; st = {}
        fs = files(b + '_activity_s{s}.json')
        if fs: st['activity'] = act_summary(act_runs(fs, 60))
        fs = files(b + '_membership_s{s}.json')
        if fs:
            st['ident'] = pooled([acc_file(p_) for p_ in fs])
            # Operator-side check (engine metrics at probe time, never used by the attacker):
            # trials in which victim load ran on both engines (>= 2 running requests each).
            busy = [t_['busy'] for p_ in fs for t_ in read(p_)['rows'] if t_.get('busy')]
            if busy:
                st['ident']['victim_split'] = {'trials': len(busy),
                                               'split': sum(min(b_) >= 2 for b_ in busy)}
        if pol == aff:
            for exp in ('cachehit_nosalt', 'cachehit_salt', 'primeonly', 'membershipreal'):
                fs = files(b + f'_{exp}_s{{s}}.json')
                if fs: st[exp] = pooled([acc_file(p_) for p_ in fs])
            if key in ('sglang', 'vllm'):
                for vc in (1, 2, 4):
                    fs = files(b + f'_sens_vc{vc}_s{{s}}.json')
                    if fs: st[f'sens_vc{vc}'] = act_summary(act_runs(fs, 30))
                fs = files(b + '_noise_s{s}.json')
                if fs: st['noise'] = act_summary(act_runs(fs, 40))
        timing[key][pol] = st


def pct0(k, n):
    """Integer percentage, rounding halves up (15/120 -> 13)."""
    return int(math.floor(100 * k / n + .5))


def cell_acc(st, chance):
    """Pooled accuracy; bold when the Wilson interval lies above guessing."""
    if not st: return '---'
    txt = f"{pct0(st['correct'], st['trials'])}\\%"
    return f'\\textbf{{{txt}}}' if st['wilson'][0] > chance else txt


def sgn2(x):
    """Signed two-decimal value for math mode, without a negative zero."""
    return '0.00' if abs(x) < .005 else f'{x:+.2f}'


def cell_act(a):
    if not a: return '--- & --- & --- & ---'
    lo, hi = a['gap_range']
    g = sgn2(a['gap_mean'])
    g = f'\\mathbf{{{g}}}' if all(a['gap_ci_excludes_zero']) else g
    sh, fr = (round(a[k] + 0) or 0 for k in ('shared_shift_ms', 'fresh_shift_ms'))
    return (f"{a['shared_mean']:.2f} & {a['fresh_mean']:.2f} & "
            f"${g}$\\,{{\\scriptsize$[{sgn2(lo)}, {sgn2(hi)}]$}} & ${sh}\\,/\\,{fr}$")


# SGLang cache-aware variants from the same-router ablation (same engines and settings).
variants = {}
for label in ('scoped', 'fixedsalt', 'complete'):
    variants[label] = {
        'activity': act_summary(act_runs([REV / f'{label}_activity_s{s}.json' for s in SEEDS], 60, True)),
        'ident': pooled([acc_file(REV / f'{label}_membership_s{s}.json', True) for s in SEEDS])}
timing['sglang_variants'] = variants


def tim_row(name, plabel, st):
    cells = [cell_acc(st.get('cachehit_nosalt'), 1 / 12), cell_acc(st.get('cachehit_salt'), 1 / 12),
             cell_act(st.get('activity')), cell_acc(st.get('ident'), .1),
             cell_acc(st.get('membershipreal'), .1), cell_acc(st.get('primeonly'), .1)]
    return f'{name} & {plabel} & ' + ' & '.join(cells) + r' \\'


def group(title):
    return r'\multicolumn{11}{@{}l}{\emph{' + title + r'}}\\'


tim_tex = []  # the first group header ('Salt-blind affinity key') is in the .tex: a
# \multicolumn cannot be the first token of an \input inside a tabular
for key, name, aff, ctl, cname in tim_routers:
    if key == 'vllm': tim_tex += [r'\addlinespace', group('Salt-scoped affinity key')]
    tim_tex.append(tim_row(name, aff.replace('_', '-'), timing[key][aff]))
    tim_tex.append(tim_row('', cname, timing[key][ctl]))
tim_tex.append(tim_row('SGLang', 'salt-first key', variants['scoped']))
tim_tex += [r'\addlinespace', group('SGLang cache-aware, attacker and workload variants')]
tim_tex.append(tim_row('SGLang', 'fixed attacker salt', variants['fixedsalt']))
tim_tex.append(tim_row('', 'full generations', variants['complete']))
assert tim_tex[-1].endswith(r' \\')
tim_tex[-1] = tim_tex[-1][:-3]  # the .tex supplies the final \\ (\bottomrule cannot follow \input)
(GEN / 'timing_rows.tex').write_text('\n'.join(tim_tex) + '\n')

# Per-trial identification signal behind each router's prefix-affine policy (distinct
# salts, K=10, three runs pooled): victim candidate's probe latency minus the median of
# the other nine. Orange = salt-blind key, blue = salt-scoped key (isolation mechanism).
id_rows = [('SGLang', TIM / 'sglang_cache_aware_membership_s{s}.json', 'blind'),
           ('Ray Serve', TIM / 'ray_prefix_membership_s{s}.json', 'blind'),
           ('AIBrix', TIM / 'aibrix_prefix-cache_membership_s{s}.json', 'blind'),
           ('SGLang, salt-first key', REV / 'scoped_membership_s{s}.json', 'scoped'),
           ('vLLM router', TIM / 'vllm_cache_aware_membership_s{s}.json', 'scoped'),
           ('SMG', TIM / 'smg_cache_aware_membership_s{s}.json', 'scoped')]
fig, ax = plt.subplots(figsize=(COL_IN, 1.95), layout='constrained')
ys = np.array([5.9, 4.9, 3.9, 2.1, 1.1, .1])
jit = np.random.default_rng(7)
XLO, XHI = -70, 135
ident_fig = {}
for y, (lab, pat, grp) in zip(ys, id_rows):
    ps = [Path(str(pat).format(s=s_)) for s_ in SEEDS]
    if PARTIAL and not all(p_.exists() for p_ in ps): continue
    rr = [t_ for p_ in ps for t_ in read(p_)['rows']]
    d = np.array([t_['victim_ms'] - t_['others_med_ms'] for t_ in rr
                  if t_['victim_ms'] is not None and t_['others_med_ms'] is not None])
    k = sum(t_['correct'] for t_ in rr); n = len(rr)
    col = ORANGE if grp == 'blind' else BLUE
    ax.scatter(np.clip(d, XLO, XHI), y + jit.uniform(-.26, .26, len(d)), s=4.5, marker='o',
               facecolor=col if grp == 'blind' else 'white', edgecolor=col, lw=.45, alpha=.75, zorder=2)
    med = float(np.median(d))
    ax.plot([med, med], [y - .38, y + .38], color=INK, lw=1.3, solid_capstyle='butt', zorder=3)
    ax.text(1.03, y, f'{pct0(k, n)}%', transform=ax.get_yaxis_transform(), ha='left', va='center',
            fontsize=6.8, fontweight='bold' if wilson(k, n)[0] > .1 else 'normal', clip_on=False)
    ident_fig[lab] = {'median_diff_ms': med, 'clipped': int(((d < XLO) | (d > XHI)).sum()),
                      'correct': k, 'trials': n}
ax.axvline(0, color=INK2, ls=(0, (1, 1.5)), lw=.8, zorder=1)
ax.text(1.03, 6.75, 'ID', transform=ax.get_yaxis_transform(), ha='left', va='center', fontsize=6.8,
        fontweight='bold')
for y, txt in [(6.75, 'salt-blind key'), (2.95, 'salt-scoped key')]:
    ax.text(XLO + 2, y, txt, fontsize=6.6, color=INK2, style='italic', ha='left', va='center',
            bbox=dict(fc='white', ec='none', pad=.6), zorder=4)
ax.set(yticks=ys, yticklabels=[r[0] for r in id_rows], xlim=(XLO, XHI), ylim=(-.5, 7.2),
       xticks=[-40, 0, 40, 80, 120],
       xlabel="Victim's candidate minus median of other nine (ms)")
ax.tick_params(axis='y', length=0)
ax.spines['left'].set_visible(False)
grid(ax, 'x')
save(fig, 'fig_ident5')
timing['ident_figure'] = ident_fig

summary = {'covert': covert, 'activity': stats, 'membership': member, 'sensitivity': sens, 'noise': noise,
           'cache_content': {f'{"salted" if s else "unsalted"}/{r}/{p}': {'correct': k, 'trials': n}
                             for (s, r, p), (k, n) in fp.items()},
           'bootstrap': {'draws': 3000, 'seed': 20261115, 'unit': 'paired round, percentile 95%'},
           'fix': fix_stats, 'fix_replication': fix_v2, 'affinity': aff_stats,
           'ray_fallback_diag': ray_diag, 'review': review, 'timing': timing,
           'source_sha256': SOURCES}
(GEN / 'statistics.json').write_text(json.dumps(summary, indent=2) + '\n')
lines = []
for (_, pol, label), s in zip(configs, stats):
    lines.append(label + f" & {s['shared']:.3f} & {s['fresh']:.3f} & {s['gap']:+.3f} & "
                 f"[{s['gap_ci'][0]:+.3f}, {s['gap_ci'][1]:+.3f}] \\\\")
(GEN / 'activity_rows.tex').write_text('\n'.join(lines) + '\n')
print('wrote generated/statistics.json and activity_rows.tex')
