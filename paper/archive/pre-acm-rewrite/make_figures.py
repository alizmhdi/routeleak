#!/usr/bin/env python3
"""Beautiful color figures for the ReplicaScope workshop paper."""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import FancyBboxPatch

ROOT = Path(__file__).resolve().parents[1]
CONT = ROOT / "results" / "contention"
FIX = ROOT / "results" / "fix"
OUT = Path(__file__).resolve().parent / "figures"
OUT.mkdir(parents=True, exist_ok=True)

# --- Palette (colorblind-friendly, warm academic) ---
INK = "#1B2838"
TEAL = "#0D7377"       # SHARED / patched / success
CORAL = "#E85D4C"      # attacker / leak / stock bug
SKY = "#3D8BDB"        # FRESH / control / victim
AMBER = "#E9A825"      # partial / warning
SLATE = "#5C6B7A"      # secondary text
MINT = "#2A9D8F"       # accent positive
CREAM = "#FBF8F3"      # panel bg
GRID = "#E6E0D6"
WHITE = "#FFFFFF"

mpl.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Helvetica Neue", "Arial", "DejaVu Sans", "sans-serif"],
    "font.size": 9.5,
    "axes.labelsize": 10,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.labelcolor": INK,
    "axes.edgecolor": INK,
    "axes.linewidth": 1.0,
    "xtick.color": INK,
    "ytick.color": INK,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
    "legend.fontsize": 8.5,
    "legend.frameon": False,
    "figure.facecolor": WHITE,
    "axes.facecolor": CREAM,
    "axes.grid": True,
    "grid.color": GRID,
    "grid.linewidth": 0.7,
    "grid.alpha": 0.9,
    "axes.axisbelow": True,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.04,
    "savefig.facecolor": WHITE,
})


def save(fig, name: str):
    fig.savefig(OUT / f"{name}.pdf")
    fig.savefig(OUT / f"{name}.png", dpi=220)
    plt.close(fig)
    print(f"wrote {name}")


def load(path: Path):
    with open(path) as f:
        return json.load(f)


def style_ax(ax, title=None):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(SLATE)
    ax.spines["bottom"].set_color(SLATE)
    if title:
        ax.set_title(title, color=INK, pad=8, loc="left")


def annotate_bars(ax, bars, fmt="{:.2f}", dy=0.025, color=INK, fontsize=7.5):
    for b in bars:
        h = b.get_height()
        if np.isnan(h):
            continue
        ax.text(b.get_x() + b.get_width() / 2, h + dy, fmt.format(h),
                ha="center", va="bottom",                 fontsize=fontsize, color=color,
                fontweight="bold")


def fig_activity_auc():
    rows = load(CONT / "analysis.json")
    short = {
        "sglang-router-0.3.2-cache_aware": "sglang\ncache_aware",
        "sglang-router-0.3.2-round_robin": "sglang\nround_robin",
        "vllm-router-0.1.17-cache_aware": "vllm\ncache_aware",
        "vllm-router-0.1.17-round_robin": "vllm\nround_robin",
    }
    labels, shared, fresh, gap = [], [], [], []
    shi, sho, fri, fro = [], [], [], []
    for r in rows:
        labels.append(short[r["tag"]])
        shared.append(r["shared_auc"])
        fresh.append(r["fresh_auc"])
        gap.append(r["specificity_gap"])
        shi.append(r["shared_auc"] - r["shared_auc_ci95"][0])
        sho.append(r["shared_auc_ci95"][1] - r["shared_auc"])
        fri.append(r["fresh_auc"] - r["fresh_auc_ci95"][0])
        fro.append(r["fresh_auc_ci95"][1] - r["fresh_auc"])

    x = np.arange(len(labels))
    w = 0.36
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.7),
                             gridspec_kw={"width_ratios": [1.6, 1.05]})

    ax = axes[0]
    b1 = ax.bar(x - w / 2, shared, w, yerr=np.vstack([shi, sho]),
                label="SHARED (co-resident)", color=TEAL, edgecolor=WHITE,
                linewidth=0.8, error_kw={"elinewidth": 1.1, "capsize": 3,
                                         "ecolor": INK, "alpha": 0.7},
                zorder=3)
    b2 = ax.bar(x + w / 2, fresh, w, yerr=np.vstack([fri, fro]),
                label="FRESH (control)", color=SKY, edgecolor=WHITE,
                linewidth=0.8, error_kw={"elinewidth": 1.1, "capsize": 3,
                                         "ecolor": INK, "alpha": 0.7},
                zorder=3)
    ax.axhline(0.5, color=CORAL, ls="--", lw=1.2, alpha=0.85, label="chance", zorder=2)
    ax.set_ylabel("Activity AUC")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0, 1.18)
    ax.legend(loc="lower left", ncol=1, handlelength=1.2)
    style_ax(ax, "(a)  Targeted vs. non-targeted probe")

    ax = axes[1]
    gap_colors = [TEAL if g > 0.2 else (AMBER if g > 0.05 else SLATE) for g in gap]
    bars = ax.bar(x, gap, color=gap_colors, edgecolor=WHITE, linewidth=0.8,
                  width=0.62, zorder=3)
    for i, g in enumerate(gap):
        ax.text(i, g + 0.025, f"{g:+.2f}", ha="center", va="bottom",
                fontsize=8.5, fontweight="bold", color=INK)
    ax.axhline(0, color=INK, lw=0.8)
    ax.set_ylabel("Specificity gap")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(-0.02, 0.68)
    style_ax(ax, "(b)  Co-residency-attributable signal")

    fig.tight_layout(w_pad=1.4)
    save(fig, "fig_activity")


def fig_membership():
    configs = [
        ("sglang\nattack", CONT / "sglang_cache_aware_membership.json", TEAL),
        ("sglang\nno-load", CONT / "sglang_cache_aware_membership_control.json", SLATE),
        ("vllm\nattack", CONT / "vllm_cache_aware_membership.json", SKY),
        ("vllm\nno-load", CONT / "vllm_cache_aware_membership_control.json", SLATE),
    ]
    labels, acc, colors = [], [], []
    chance = 0.1
    for lab, p, c in configs:
        s = load(p)["summary"]
        labels.append(lab)
        acc.append(s["top1_accuracy"])
        colors.append(c)
        chance = s.get("chance", 0.1)

    fig, ax = plt.subplots(figsize=(3.55, 2.55))
    x = np.arange(len(labels))
    bars = ax.bar(x, acc, color=colors, edgecolor=WHITE, linewidth=0.8,
                  width=0.68, zorder=3)
    annotate_bars(ax, bars, dy=0.035, fontsize=8.5)
    ax.axhline(chance, color=CORAL, ls="--", lw=1.3, label=f"chance ({chance:.2f})", zorder=2)
    ax.set_ylabel("Top-1 membership accuracy")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0, 1.22)
    ax.legend(loc="upper right")
    style_ax(ax, "Which of K=10 prompts?  (salt on)")
    fig.tight_layout()
    save(fig, "fig_membership")


def fig_sensitivity():
    conc = [1, 2, 4, 8]
    sgl_auc, sgl_ttft, vll_auc, vll_ttft = [], [], [], []
    sgl_idle, vll_idle = [], []
    for c in conc:
        sg = load(CONT / f"sglang_cache_aware_sens_vc{c}.json")["summary"]
        vl = load(CONT / f"vllm_cache_aware_sens_vc{c}.json")["summary"]
        sgl_auc.append(sg["shared_auc"])
        sgl_ttft.append(sg["shared_active_med_ms"])
        sgl_idle.append(sg["shared_idle_med_ms"])
        vll_auc.append(vl["shared_auc"])
        vll_ttft.append(vl["shared_active_med_ms"])
        vll_idle.append(vl["shared_idle_med_ms"])

    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.65))

    ax = axes[0]
    ax.fill_between(conc, 0.5, 1.08, color=TEAL, alpha=0.06, zorder=0)
    ax.plot(conc, sgl_auc, "o-", color=TEAL, lw=2.2, ms=7, label="sglang cache_aware",
            markerfacecolor=WHITE, markeredgewidth=2.0, zorder=3)
    ax.plot(conc, vll_auc, "s-", color=SKY, lw=2.0, ms=6.5, label="vllm cache_aware",
            markerfacecolor=WHITE, markeredgewidth=2.0, zorder=3)
    ax.axhline(0.5, color=CORAL, ls="--", lw=1.2, alpha=0.8, zorder=1)
    ax.set_xlabel("Victim concurrency")
    ax.set_ylabel("SHARED AUC")
    ax.set_xticks(conc)
    ax.set_ylim(0.42, 1.08)
    ax.legend(loc="lower right")
    style_ax(ax, "(a)  Detectability vs. victim load")

    ax = axes[1]
    ax.plot(conc, sgl_ttft, "o-", color=TEAL, lw=2.2, ms=7, label="sglang active",
            markerfacecolor=WHITE, markeredgewidth=2.0, zorder=3)
    ax.plot(conc, sgl_idle, "o--", color=TEAL, lw=1.4, ms=5, alpha=0.55,
            label="sglang idle", zorder=2)
    ax.plot(conc, vll_ttft, "s-", color=SKY, lw=2.0, ms=6.5, label="vllm active",
            markerfacecolor=WHITE, markeredgewidth=2.0, zorder=3)
    ax.plot(conc, vll_idle, "s--", color=SKY, lw=1.4, ms=5, alpha=0.55,
            label="vllm idle", zorder=2)
    ax.set_xlabel("Victim concurrency")
    ax.set_ylabel("Median probe TTFT (ms)")
    ax.set_xticks(conc)
    ax.legend(loc="upper left", fontsize=7.5, ncol=2)
    style_ax(ax, "(b)  Signal magnitude")

    fig.tight_layout(w_pad=1.4)
    save(fig, "fig_sensitivity")


def fig_fix_validation():
    stock = load(FIX / "STOCK.json")["fields"]
    patched = load(FIX / "PATCHED.json")["fields"]
    order = ["none", "image", "chat_template_kwargs", "lora_path", "extra_key", "salt"]
    labels = ["none\n(text)", "image", "template\nkwargs", "lora", "extra_key", "salt"]
    s_m = [stock[k]["mean_coloc"] for k in order]
    p_m = [patched[k]["mean_coloc"] for k in order]
    s_lo = [stock[k]["mean_coloc"] - stock[k]["ci95"][0] for k in order]
    s_hi = [stock[k]["ci95"][1] - stock[k]["mean_coloc"] for k in order]
    p_lo = [patched[k]["mean_coloc"] - patched[k]["ci95"][0] for k in order]
    p_hi = [patched[k]["ci95"][1] - patched[k]["mean_coloc"] for k in order]

    x = np.arange(len(order))
    w = 0.38
    fig, ax = plt.subplots(figsize=(7.2, 2.75))
    ax.bar(x - w / 2, s_m, w, yerr=np.vstack([s_lo, s_hi]),
           label="STOCK smg", color=CORAL, edgecolor=WHITE, linewidth=0.8,
           error_kw={"elinewidth": 1.0, "capsize": 2.5, "ecolor": INK, "alpha": 0.65},
           zorder=3)
    ax.bar(x + w / 2, p_m, w, yerr=np.vstack([p_lo, p_hi]),
           label="PATCHED smg", color=TEAL, edgecolor=WHITE, linewidth=0.8,
           error_kw={"elinewidth": 1.0, "capsize": 2.5, "ecolor": INK, "alpha": 0.65},
           zorder=3)
    ax.axhline(0.5, color=SLATE, ls="--", lw=1.3, label="chance (0.50)", zorder=2)
    # highlight fixed region
    ax.axvspan(0.55, 2.45, color=MINT, alpha=0.10, zorder=0)
    ax.text(1.5, 1.08, "fixed by patch", ha="center", fontsize=8,
            color=TEAL, fontweight="bold")
    ax.set_ylabel("Co-location rate")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0, 1.18)
    ax.legend(ncol=3, loc="upper right")
    style_ax(ax, "Routing-key fix on real smg binaries  ·  5 seeds × 60 prefixes")
    fig.tight_layout()
    save(fig, "fig_fix")


def fig_ttft_channels():
    rows = [
        ("sglang\ncache_aware", CONT / "sglang_cache_aware_activity.json"),
        ("sglang\nround_robin", CONT / "sglang_round_robin_activity.json"),
        ("vllm\ncache_aware", CONT / "vllm_cache_aware_activity.json"),
        ("vllm\nround_robin", CONT / "vllm_round_robin_activity.json"),
    ]
    labels, active, idle = [], [], []
    for lab, p in rows:
        s = load(p)["summary"]
        labels.append(lab)
        active.append(s["shared_active_med_ms"])
        idle.append(s["shared_idle_med_ms"])

    x = np.arange(len(labels))
    w = 0.36
    fig, ax = plt.subplots(figsize=(3.55, 2.6))
    b1 = ax.bar(x - w / 2, active, w, label="victim ACTIVE", color=CORAL,
                edgecolor=WHITE, linewidth=0.8, zorder=3)
    b2 = ax.bar(x + w / 2, idle, w, label="victim IDLE", color=SKY,
                edgecolor=WHITE, linewidth=0.8, zorder=3)
    annotate_bars(ax, b1, fmt="{:.0f}", dy=3.5, fontsize=7)
    annotate_bars(ax, b2, fmt="{:.0f}", dy=3.5, fontsize=7)
    ax.set_ylabel("Median SHARED TTFT (ms)")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0, max(active) * 1.22)
    ax.legend(loc="upper right")
    style_ax(ax, "Contention on co-resident probe")
    fig.tight_layout()
    save(fig, "fig_ttft")


def fig_defense_matrix():
    attacks = [
        "Cache-timing FP",
        "Image / template place.",
        "Cred / ctrl header",
        "Contention activity",
        "Contention membership",
    ]
    defenses = ["cache_salt", "Key complete", "Hdr allow-list", "Replica partition"]
    # 2=closes, 1=partial, 0=survives, -1=n/a
    M = np.array([
        [2, 1, -1, 2],
        [0, 2, -1, 2],
        [0, 0, 2, 0],
        [0, 0, 0, 2],
        [0, 1, 0, 2],
    ], dtype=float)

    # colors: n/a, survives, partial, closes
    colors = [GRID, CORAL, AMBER, TEAL]
    cmap = LinearSegmentedColormap.from_list("def", colors, N=4)
    plot = np.zeros_like(M)
    plot[M == -1] = 0
    plot[M == 0] = 1
    plot[M == 1] = 2
    plot[M == 2] = 3

    fig, ax = plt.subplots(figsize=(5.6, 2.7))
    ax.set_facecolor(WHITE)
    im = ax.imshow(plot, cmap=cmap, aspect="auto", vmin=-0.5, vmax=3.5)
    labels_cell = {2: "closes", 1: "partial", 0: "survives", -1: "—"}
    for i in range(M.shape[0]):
        for j in range(M.shape[1]):
            val = int(M[i, j])
            txt = labels_cell[val]
            # dark text on amber/grid, white on teal/coral
            tc = WHITE if plot[i, j] in (1, 3) else INK
            ax.text(j, i, txt, ha="center", va="center",
                    color=tc, fontsize=8.5, fontweight="bold")
    ax.set_xticks(range(len(defenses)))
    ax.set_xticklabels(defenses, rotation=18, ha="right")
    ax.set_yticks(range(len(attacks)))
    ax.set_yticklabels(attacks)
    ax.set_title("No single mitigation closes every channel",
                 color=INK, pad=10, loc="left", fontweight="bold")
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.tick_params(length=0, colors=INK)
    ax.set_xticks(np.arange(-0.5, 4, 1), minor=True)
    ax.set_yticks(np.arange(-0.5, 5, 1), minor=True)
    ax.grid(which="minor", color=WHITE, linewidth=2.5)
    ax.tick_params(which="minor", bottom=False, left=False)
    fig.tight_layout()
    save(fig, "fig_matrix")


def main():
    fig_activity_auc()
    fig_membership()
    fig_sensitivity()
    fig_fix_validation()
    fig_ttft_channels()
    fig_defense_matrix()
    print("done →", OUT)


if __name__ == "__main__":
    main()
