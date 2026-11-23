#!/usr/bin/env python3
"""Rebuild publication figures and numerical tables from saved results only.

No serving experiments are run. CIs for AUCs and their paired difference use
3,000 paired-row bootstrap draws. Binomial proportions use Wilson intervals.
The fix figure shows every recorded seed and recomputes Student t intervals
(df=4) from the five rounded seed-level rates; original JSONs are unchanged.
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
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
OUT = HERE / 'figures'
GEN = HERE / 'generated'
CONT = ROOT / 'results/contention'
OUT.mkdir(exist_ok=True)
GEN.mkdir(exist_ok=True)
TEAL, BLUE, ORANGE, GRAY = '#007C78', '#3479B4', '#CC6435', '#646B73'
INK = '#222B34'
SOURCES = {}
plt.rcParams.update({
    'font.family': 'DejaVu Sans', 'font.size': 8,
    'axes.labelsize': 8, 'axes.titlesize': 8.5, 'axes.titleweight': 'bold',
    'xtick.labelsize': 7.2, 'ytick.labelsize': 7.2, 'legend.fontsize': 7,
    'axes.spines.top': False, 'axes.spines.right': False,
    'axes.linewidth': .65, 'lines.linewidth': 1.5,
    'axes.edgecolor': GRAY, 'text.color': INK, 'axes.labelcolor': INK,
    'pdf.fonttype': 42, 'ps.fonttype': 42,
    'figure.facecolor': 'white', 'axes.facecolor': 'white',
})

def read(path):
    SOURCES[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return json.loads(path.read_text())

def save(fig, name):
    fig.savefig(OUT / (name + '.pdf'), bbox_inches='tight', pad_inches=.04)
    fig.savefig(OUT / (name + '.png'), bbox_inches='tight', pad_inches=.04, dpi=240)
    plt.close(fig)
    print('wrote', name)

def finish(ax, ylim=None):
    ax.grid(axis='y', color='#E5E8EB', linewidth=.55)
    ax.set_axisbelow(True)
    if ylim: ax.set_ylim(*ylim)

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
        boots.append((aa, bb, aa-bb))
    ci = np.quantile(boots, [.025, .975], axis=0)
    return {'n':len(rows), 'n_active':int(lab.sum()), 'shared':a, 'fresh':b, 'gap':a-b,
            'shared_ci':ci[:,0].tolist(), 'fresh_ci':ci[:,1].tolist(), 'gap_ci':ci[:,2].tolist(),
            'shared_active_median':float(np.median(sh[lab])),
            'shared_idle_median':float(np.median(sh[~lab]))}

def wilson(k,n):
    z=1.959963984540054; p=k/n; den=1+z*z/n
    mid=(p+z*z/(2*n))/den
    h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return max(0,mid-h), min(1,mid+h)

configs = [('sglang','cache_aware','SGLang / cache-aware'),
           ('sglang','round_robin','SGLang / round-robin'),
           ('vllm','cache_aware','vLLM / cache-aware'),
           ('vllm','round_robin','vLLM / round-robin')]
act = [read(CONT / f'{r}_{p}_activity.json') for r,p,_ in configs]
stats = [activity_stats(d) for d in act]

# 1: raw latency distributions: the four full empirical distributions, no smoothing.
fig,ax=plt.subplots(figsize=(3.30,2.10),layout='constrained')
for kind,color in [('shared',TEAL),('fresh',BLUE)]:
    for active,ls in [(True,'-'),(False,'--')]:
        xs=np.sort([r[kind+'_ms'] for r in act[0]['rows'] if r['active']==active])
        ax.step(xs,np.arange(1,len(xs)+1)/len(xs),where='post',color=color,ls=ls,
                label=f'{kind.upper()}, '+('active' if active else 'idle'))
ax.set(xlabel='Time to first stream event (ms)',ylabel='Empirical CDF',ylim=(0,1.03))
ax.legend(loc='lower right',handlelength=1.8,fontsize=6.4)
finish(ax);save(fig,'fig_latency')

# 2: AUC estimates and paired differences.
fig,(ax,bx)=plt.subplots(1,2,figsize=(7.0,2.30),layout='constrained',gridspec_kw={'width_ratios':[1.5,1]})
y=np.arange(4)[::-1]
for key,off,col,m,label in [('shared',.11,TEAL,'o','SHARED prefix'),('fresh',-.11,BLUE,'s','FRESH prefix')]:
    v=np.array([s[key] for s in stats]);ci=np.array([s[key+'_ci'] for s in stats])
    ax.errorbar(v,y+off,xerr=np.maximum(0,np.array([v-ci[:,0],ci[:,1]-v])),fmt=m,
                color=col,capsize=2,ms=4,label=label)
ax.axvline(.5,color=GRAY,ls=':',lw=1)
ax.set(yticks=y,yticklabels=[x[2] for x in configs],xlabel='Activity ROC-AUC',xlim=(.30,1.04),ylim=(-.5,3.6))
ax.set_title('(a) Activity discrimination',loc='left')
ax.legend(loc='lower left',bbox_to_anchor=(0,1.13),ncol=2,fontsize=7)
ax.grid(axis='x',color='#E5E8EB',lw=.55)
v=np.array([s['gap'] for s in stats]);ci=np.array([s['gap_ci'] for s in stats])
bx.errorbar(v,y,xerr=np.maximum(0,np.array([v-ci[:,0],ci[:,1]-v])),fmt='o',color=ORANGE,capsize=2,ms=4)
for yy,vv in zip(y,v): bx.annotate(f'{vv:+.3f}',(vv,yy),xytext=(0,8),textcoords='offset points',ha='center',fontsize=7)
bx.axvline(0,color=GRAY,ls=':',lw=1)
bx.set(xlabel='AUC(SHARED) − AUC(FRESH)',xlim=(-.10,.72),ylim=(-.5,3.6),yticks=y,yticklabels=[])
bx.set_title('(b) Prefix selectivity',loc='left');bx.grid(axis='x',color='#E5E8EB',lw=.55)
save(fig,'fig_activity')

# 3: cache-content fingerprinting; summary-only unsalted/salted runs remain separate.
p=ROOT/'results/real_attack.jsonl';SOURCES[str(p.relative_to(ROOT))]=hashlib.sha256(p.read_bytes()).hexdigest()
base={d['tag']:d for d in map(json.loads,p.read_text().splitlines())}
fig,ax=plt.subplots(figsize=(3.30,2.10),layout='constrained')
x=np.arange(4)
for off,salted,color,label in [(-.16,False,ORANGE,'No salt (60 trials)'),(.16,True,TEAL,'Distinct salts (40 trials)')]:
    vals=[];lo=[];hi=[]
    for r,p,_ in configs:
        tag = f'{"sglang-router-0.3.2" if r=="sglang" else "vllm-router-0.1.17"}-{p}'
        d = read(CONT/f'{r}_{p}_salted_fingerprint.json') if salted else base[tag]
        assert d['K']==12
        n=d['trials'];k=round(d['top1_accuracy']*n);v=k/n;ci=wilson(k,n)
        vals.append(v);lo.append(v-ci[0]);hi.append(ci[1]-v)
    ax.errorbar(x+off,vals,yerr=np.maximum(0,[lo,hi]),fmt='o' if salted else 's',color=color,capsize=2,ms=4,label=label)
ax.axhline(1/12,color=GRAY,ls=':',lw=1)
ax.text(3.55,1/12+.02,'1/12',ha='right',fontsize=6.5,color=GRAY)
ax.set(xticks=x,xticklabels=['SGL\nCA','SGL\nRR','vLLM\nCA','vLLM\nRR'],ylabel='Top-1 accuracy',ylim=(-.015,1.13))
ax.legend(loc='upper center',bbox_to_anchor=(.5,1.20),ncol=1,fontsize=6.6)
finish(ax);save(fig,'fig_fingerprint')

# 4: K-way identification and controls; Wilson intervals avoid zero uncertainty at 40/40.
fig,ax=plt.subplots(figsize=(3.30,2.12),layout='constrained')
member=[]
for i,(r,ctrl) in enumerate([('sglang',False),('sglang',True),('vllm',False),('vllm',True)]):
    d = read(CONT/f'{r}_cache_aware_membership{"_control" if ctrl else ""}.json')
    n=len(d['rows']);k=sum(t['correct'] for t in d['rows']);v=k/n;ci=wilson(k,n)
    assert abs(v-d['summary']['top1_accuracy'])<.00051
    member.append({'router':r,'control':ctrl,'correct':k,'n':n,'accuracy':v,'ci':ci})
    ax.errorbar(i,v,yerr=np.maximum(0,[[v-ci[0]],[ci[1]-v]]),fmt='o' if not ctrl else 's',color=GRAY if ctrl else TEAL if r=='sglang' else BLUE,capsize=3,ms=5)
    ax.annotate(f'{k}/{n}',(i,ci[1]),xytext=(0,4),textcoords='offset points',ha='center',fontsize=7)
ax.axhline(.1,color=GRAY,ls=':',lw=1)
ax.set(xticks=range(4),xticklabels=['SGL\nload','SGL\nprime only','vLLM\nload','vLLM\nprime only'],ylabel='Top-1 accuracy (K = 10)',ylim=(-.01,1.18),xlim=(-.5,3.5))
finish(ax);save(fig,'fig_membership')

# 5: sensitivity with uncertainty, retaining the non-monotonic AUC at concurrency two.
fig,(ax,bx)=plt.subplots(1,2,figsize=(7,2.18),layout='constrained')
sens=[]
for r,col,mark,label in [('sglang',TEAL,'o','SGLang'),('vllm',BLUE,'s','vLLM')]:
    ss=[activity_stats(read(CONT/f'{r}_cache_aware_sens_vc{c}.json')) for c in [1,2,4,8]]
    sens.append({'router':r,'runs':ss})
    v=np.array([s['shared'] for s in ss]);ci=np.array([s['shared_ci'] for s in ss])
    ax.errorbar([1,2,4,8],v,yerr=np.maximum(0,[v-ci[:,0],ci[:,1]-v]),color=col,marker=mark,capsize=2,ms=4,label=label)
    bx.plot([1,2,4,8],[s['shared_active_median'] for s in ss],marker=mark,color=col,label=label+' active',ms=4)
    bx.plot([1,2,4,8],[s['shared_idle_median'] for s in ss],marker=mark,color=col,ls='--',label=label+' idle',ms=3)
ax.axhline(.5,color=GRAY,ls=':',lw=1)
ax.set(ylabel='SHARED activity ROC-AUC',ylim=(.4,1.04),xlabel='Concurrent victim workers',xticks=[1,2,4,8])
bx.set(ylabel='Median SHARED latency (ms)',xlabel='Concurrent victim workers',xticks=[1,2,4,8],ylim=(25,145))
ax.set_title('(a) Discrimination (30 rounds per point)',loc='left');bx.set_title('(b) Latency under active and idle load',loc='left')
ax.legend(loc='lower right');bx.legend(loc='upper left',ncol=2,fontsize=6.6)
finish(ax);finish(bx);save(fig,'fig_sensitivity')

# 6: fix validation; five seeds with recomputed t intervals (df=4).
stock=read(ROOT/'results/fix/STOCK.json');patch=read(ROOT/'results/fix/PATCHED.json')
fields=['none','image','chat_template_kwargs','lora_path','extra_key','salt']
fix_stats={}
for tag,d in [('stock',stock),('patched',patch)]:
    fix_stats[tag]={}
    for field in fields:
        seedvals=np.array(d['fields'][field]['per_seed'])
        mean=float(np.mean(seedvals))
        half=2.7764451051977987*float(np.std(seedvals,ddof=1))/math.sqrt(len(seedvals))
        fix_stats[tag][field]={'mean':mean,'ci':[mean-half,mean+half],
                              'n_seeds':len(seedvals),'method':'95% Student t, df=4'}
fig,ax=plt.subplots(figsize=(7,2.24),layout='constrained')
for off,d,col,marker,label in [(-.15,stock,ORANGE,'s','Stock SMG'),(.15,patch,TEAL,'o','Patched SMG')]:
    tag='stock' if d is stock else 'patched'
    vals=np.array([fix_stats[tag][f]['mean'] for f in fields])
    ci=np.array([fix_stats[tag][f]['ci'] for f in fields])
    for i,f in enumerate(fields):
        seedvals=d['fields'][f]['per_seed']
        ax.scatter(i+off+np.linspace(-.035,.035,len(seedvals)),seedvals,s=10,facecolors='none',edgecolors=col,alpha=.55,zorder=2)
    ax.errorbar(np.arange(6)+off,vals,yerr=np.maximum(0,[vals-ci[:,0],ci[:,1]-vals]),fmt=marker,color=col,capsize=3,ms=5,label=label,zorder=3)
ax.axhline(.5,color=GRAY,ls=':',lw=1,label='Uniform reference (0.50)')
ax.set(xticks=range(6),xticklabels=['Identical\nrequest','Different\nimage','Different\ntemplate kwargs','Different\nLoRA','Different\nextra key','Different\nsalt'],ylabel='Co-location rate',ylim=(.32,1.12))
ax.legend(loc='upper right',ncol=3,fontsize=7);finish(ax);save(fig,'fig_fix')

# 7: noise controls (both probe types; avoid implying background noise is invisible).
noise=[]
for r in ['sglang','vllm']:
    noise.append({'router':r,**activity_stats(read(CONT/f'{r}_cache_aware_noise.json'))})

# Machine-readable provenance; paper tables derive from precisely the same computations.
covert=read(CONT/'sglang_cache_aware_covert.json')['summary']
summary={'covert':covert,'activity':stats,'membership':member,'sensitivity':sens,'noise':noise,
         'bootstrap':{'draws':3000,'seed':20261115,'unit':'paired round, percentile 95%'},
         'fix':fix_stats,'source_sha256':SOURCES}
(GEN/'statistics.json').write_text(json.dumps(summary,indent=2)+'\n')
lines=[]
for (_,pol,label),s in zip(configs,stats):
    lines.append(label.replace(' / ',' / ')+f" & {s['shared']:.3f} & {s['fresh']:.3f} & {s['gap']:+.3f} & [{s['gap_ci'][0]:+.3f}, {s['gap_ci'][1]:+.3f}] \\\\")
(GEN/'activity_rows.tex').write_text('\n'.join(lines)+'\n')
print('wrote generated/statistics.json and activity_rows.tex')
