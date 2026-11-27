"""Stratified random subset of human profiles for the LLM persona runs.

20 of the 105 personas: 10 whose human was in condition A and 10 in condition B, with commute-mode groups
(public transit / car / bike, walk or other) allocated in proportion to the full sample (largest remainder).
Among N_DRAWS such stratified random draws (fixed random seed, so reproducible), the draw whose role-group and
start-time-flexibility shares are closest to the full sample is kept (rerandomization; total absolute deviation).

Inputs : participants_live_*.csv (admin export) and analysis/agent_urls.csv
Output : analysis/agent_subset_20.csv (run checklist: one row per persona, columns for each model x condition)

Usage: python analysis/select_agent_subset.py <participants_live_*.csv>
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
N_PER_CONDITION = 10
RANDOM_SEED = 20261127
N_DRAWS = 2000


def role_group(r):
    return {'Sloan Fellow': 'Sloan Fellow', 'Other MIT student': 'Other MIT student'}.get(r, 'Other (MBA, staff, other)')


def mode_group(m):
    if m in ('Subway / rail', 'Bus', 'Company shuttle'):
        return 'Public transit'
    if m in ('Car', 'Taxi / ride-hail'):
        return 'Car'
    return 'Bike / walk / other'


def allocate(counts, total):
    """Largest-remainder proportional allocation."""
    quota = counts / counts.sum() * total
    base = np.floor(quota).astype(int)
    rest = total - base.sum()
    order = (quota - base).sort_values(ascending=False).index[:rest]
    base[order] += 1
    return base


def main():
    p = pd.read_csv(sys.argv[1])
    urls = pd.read_csv(os.path.join(HERE, 'agent_urls.csv'))
    df = urls.merge(p, left_on='human_participant_id', right_on='participant_id', how='left', validate='one_to_one')
    df['role_group'] = df.profile_current_role.map(role_group)
    df['mode_group'] = df.profile_commute_mode.map(mode_group)
    rng = np.random.default_rng(RANDOM_SEED)

    def draw():
        picked = []
        for cond in ('A', 'B'):
            sub = df[df.human_condition == cond]
            alloc = allocate(sub.mode_group.value_counts(), N_PER_CONDITION)
            for grp, k in alloc.items():
                pool = sub[sub.mode_group == grp]
                picked.extend(rng.choice(pool.index.to_numpy(), size=int(k), replace=False).tolist())
        return picked

    target = {c: df[c].value_counts(normalize=True) for c in ('role_group', 'profile_start_time_flexibility')}

    def distance(idx):
        sub = df.loc[idx]
        return sum((sub[c].value_counts(normalize=True).reindex(t.index, fill_value=0) - t).abs().sum() for c, t in target.items())

    best = min((draw() for _ in range(N_DRAWS)), key=distance)
    picked = best
    sel = df.loc[sorted(picked)].copy()
    sel = sel.sort_values('persona').reset_index(drop=True)
    out = pd.DataFrame({
        'no': range(1, len(sel) + 1),
        'persona': sel.persona,
        'human_condition': sel.human_condition,
        'role': sel.profile_current_role,
        'commute_mode': sel.profile_commute_mode,
        'start_time_flexibility': sel.profile_start_time_flexibility,
        'work_experience': sel.profile_work_experience,
        'seed': sel['seed_x'] if 'seed_x' in sel else sel['seed'],
        'prompt_A_file': 'agent_prompts/' + sel.persona + '_A.txt',
        'prompt_B_file': 'agent_prompts/' + sel.persona + '_B.txt',
        'url_A': sel.url_A,
        'url_B': sel.url_B,
        'assignee': '',
        'claude_A_done': '',
        'claude_B_done': '',
        'chatgpt_A_done': '',
        'chatgpt_B_done': '',
        'notes': '',
    })
    out.to_csv(os.path.join(HERE, 'agent_subset_20.csv'), index=False, encoding='utf-8-sig')

    # balance report: subset vs full sample
    def share(s):
        return (s.value_counts(normalize=True) * 100).round(0)
    for col in ['human_condition', 'mode_group', 'role_group', 'profile_start_time_flexibility', 'profile_work_experience']:
        rep = pd.concat({'all_105 %': share(df[col]), 'subset_20 %': share(sel[col])}, axis=1).fillna(0)
        print(f'\n{col}\n{rep.to_string()}')
    print('\nselected:', ', '.join(out.persona))


if __name__ == '__main__':
    main()
