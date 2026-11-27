"""Human vs LLM (agent-mode) comparison.

Usage: python analysis/llm_compare.py <participants_live.csv> <choices_long_live.csv> \
                                      <participants_agent.csv> <choices_long_agent.csv> <out_dir>
Model labels come from analysis/agent_run_models.csv (runs not listed there, or use_in_analysis = False, are dropped).
"""
import json
import os
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from scipy import optimize, stats

HERE = os.path.dirname(os.path.abspath(__file__))
hp, hc, ap, ac, OUT = sys.argv[1:6]
os.makedirs(OUT, exist_ok=True)

H, HC = pd.read_csv(hp), pd.read_csv(hc)
A, AC = pd.read_csv(ap), pd.read_csv(ac)
lab = pd.read_csv(os.path.join(HERE, 'agent_run_models.csv'))
lab = lab[lab.use_in_analysis]
A = A.merge(lab[['participant_id', 'model']], on='participant_id')
A = A[A.agent_persona != 'P001']                      # pilot persona, not in the subset
AC = AC.merge(A[['participant_id', 'model']], on='participant_id')
H['group'], HC['group'] = 'Human', 'Human'
A['group'], AC['group'] = A.model, AC.model
P = pd.concat([H, A], ignore_index=True)
C = pd.concat([HC, AC], ignore_index=True)
groups = ['Human'] + sorted(A.model.unique())
res = {'n': P.groupby(['group', 'condition']).size().unstack().to_dict()}


# ---------- conditional logit with participant-clustered SEs ----------
def clogit(df, xs):
    X = df[xs].to_numpy(float); y = df.chosen.to_numpy(float)
    gi = pd.factorize(df.participant_id + '_' + df.task_index.astype(str))[0]; G = gi.max() + 1
    pid = pd.factorize(df.participant_id)[0]

    def parts(b):
        v = X @ b; vm = np.zeros(G); np.maximum.at(vm, gi, v)
        ev = np.exp(v - vm[gi]); den = np.bincount(gi, ev, G)
        return v, vm, ev, den

    def nll(b):
        v, vm, ev, den = parts(b); return -(y * (v - vm[gi] - np.log(den[gi]))).sum()

    def score(b):
        v, vm, ev, den = parts(b); return (y - ev / den[gi])[:, None] * X

    grad = lambda b: -score(b).sum(0)
    r = optimize.minimize(nll, np.zeros(len(xs)), jac=grad, method='BFGS', options={'gtol': 1e-8, 'maxiter': 3000})
    b = r.x; k = len(xs); Hm = np.zeros((k, k)); e = 1e-5
    for j in range(k):
        d = np.zeros(k); d[j] = e; Hm[:, j] = (grad(b + d) - grad(b - d)) / (2 * e)
    Hi = np.linalg.pinv(Hm); S = np.zeros((pid.max() + 1, k)); np.add.at(S, pid, score(b))
    nc = pid.max() + 1; V = Hi @ (S.T @ S) @ Hi * nc / (nc - 1); se = np.sqrt(np.clip(np.diag(V), 0, None))
    return {x: {'b': round(b[i], 3), 'se': round(se[i], 3), 'p': round(2 * stats.norm.sf(abs(b[i] / se[i])), 4) if se[i] > 0 else None}
            for i, x in enumerate(xs)}


C['early'] = (C.alt_kind == 'early').astype(float)
C['late'] = (C.alt_kind == 'late').astype(float)
C['fare'] = C.alt_fare_cents / 100
C['B'] = (C.condition == 'B').astype(float)
C['fareB'] = C.fare * C.B
C['off_shift60'] = ((C.alt_kind != 'peak') & (C.shift_min == 60)).astype(float)
C['packed'] = (C.alt_crowding == 'packed').astype(float)
C['standing'] = (C.alt_crowding == 'standing').astype(float)
C['earlyB'] = C.early * C.B
# 'late' is never chosen by the LLM runs, so its constant is not identified there: drop late alternatives for LLM models
xs = ['early', 'fare', 'off_shift60', 'packed', 'standing', 'fareB', 'earlyB']
res['clogit'] = {}
for g in groups:
    d = C[C.group == g]
    if g != 'Human':
        d = d[d.alt_kind != 'late']
        res['clogit'][g] = clogit(d, xs)
    else:
        res['clogit'][g] = clogit(d, xs[:1] + ['late'] + xs[1:])

# ---------- descriptives ----------
ch = C[C.chosen == 1].copy(); ch['off'] = (ch.alt_kind != 'peak').astype(int)
res['offpeak_by_discount'] = {g: ch[ch.group == g].pivot_table(index='day_discount_pct', columns='condition', values='off').round(3).to_dict() for g in groups}
P['err'] = P.estimate_error_cents / 100; P['ae'] = P.err.abs()
res['estimate'] = P.groupby(['group', 'condition']).agg(err_median=('err', 'median'), abs_err_median=('ae', 'median'),
                                                       abs_err_mean=('ae', 'mean'), recall=('recall_correct', 'mean'),
                                                       confidence=('estimate_confidence', 'mean')).round(2).reset_index().to_dict('records')
# LPM slope per 10pp discount, by group, with condition interaction
res['lpm'] = {}
for g in groups:
    d = ch[ch.group == g].assign(d10=lambda x: x.day_discount_pct / 10, Bc=lambda x: (x.condition == 'B').astype(int))
    m = smf.ols('off ~ d10*Bc', d).fit(cov_type='cluster', cov_kwds={'groups': pd.factorize(d.participant_id)[0]})
    res['lpm'][g] = {k: {'b': round(m.params[k], 3), 'se': round(m.bse[k], 3), 'p': round(m.pvalues[k], 4)} for k in m.params.index}

# ---------- matched human vs LLM on the same persona (same seed -> identical tasks) ----------
urls = pd.read_csv(os.path.join(HERE, 'agent_urls.csv'))
hm = HC[HC.chosen == 1].merge(urls[['persona', 'human_participant_id']], left_on='participant_id', right_on='human_participant_id')
match = {}
for g in groups[1:]:
    am = AC[(AC.chosen == 1) & (AC.model == g)]
    j = am.merge(hm[['persona', 'condition', 'task_index', 'alt_kind']], left_on=['agent_persona', 'condition', 'task_index'],
                 right_on=['persona', 'condition', 'task_index'], suffixes=('_llm', '_human'))
    match[g] = {'tasks': int(len(j)), 'personas': int(j.agent_persona.nunique()),
                'same_alt_share': round(float((j.alt_kind_llm == j.alt_kind_human).mean()), 3),
                'same_peak_vs_offpeak_share': round(float(((j.alt_kind_llm == 'peak') == (j.alt_kind_human == 'peak')).mean()), 3)}
    pa = A[A.model == g].pivot_table(index='agent_persona', columns='condition', values='n_offpeak_time').dropna()
    match[g]['paired_personas'] = int(len(pa)); match[g]['identical_offpeak_count_A_B'] = int((pa.A == pa.B).sum())
    lt = AC[(AC.chosen == 1) & (AC.model == g)].pivot_table(index=['agent_persona', 'task_index'], columns='condition', values='alt_kind', aggfunc='first').dropna()
    match[g]['same_choice_A_vs_B_share'] = round(float((lt.A == lt.B).mean()), 3)
res['matched'] = match

# ---------- figure ----------
fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=200)
style = {'A': '-', 'B': '--'}
colors = {'Human': '#4f46e5', 'Claude': '#d97706', 'ChatGPT': '#059669'}
for g in groups:
    for cond in 'AB':
        d = ch[(ch.group == g) & (ch.condition == cond)]
        per = d.groupby(['day_discount_pct', 'participant_id']).off.mean().groupby(level=0)
        mean = per.mean(); se = per.sem().fillna(0)
        x = mean.index.to_numpy()
        ax.errorbar(x + (0.6 if cond == 'B' else -0.6) + (0 if g == 'Human' else 1.2), mean * 100, yerr=1.96 * se * 100,
                    fmt='o' + style[cond], color=colors.get(g, 'gray'), capsize=3, lw=1.6, ms=4,
                    label=f'{g} – {"A: fares shown" if cond == "A" else "B: fares hidden"} (n={d.participant_id.nunique()})',
                    alpha=1 if cond == 'A' else 0.8)
ax.set_xticks([0, 15, 30, 45]); ax.set_xticklabels(['0%', '15%', '30%', '45%'])
ax.set_xlabel('Off-peak discount on that day'); ax.set_ylabel('Off-peak choice (%)'); ax.set_ylim(0, 105)
ax.grid(axis='y', alpha=0.3); ax.spines[['top', 'right']].set_visible(False)
ax.legend(fontsize=7.5, frameon=False, loc='upper left')
ax.set_title('Off-peak choice by discount: humans vs LLM personas (95% CI)', fontsize=10)
fig.tight_layout(); fig.savefig(os.path.join(OUT, 'fig_offpeak_human_vs_llm.png'))

json.dump(res, open(os.path.join(OUT, 'llm_compare_results.json'), 'w'), indent=1, default=str)
print(json.dumps({k: res[k] for k in ['n', 'lpm', 'matched']}, indent=1, default=str))
print(json.dumps(res['clogit'], indent=1))
print(pd.DataFrame(res['estimate']).to_string(index=False))
