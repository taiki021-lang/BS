"""Build one LLM persona prompt per human participant and condition (A and B).

Inputs : participants_live_*.csv (admin export) and analysis/agent_urls.csv.
Outputs: analysis/agent_prompts.csv (persona, condition, url, prompt) and
         analysis/agent_prompts/<persona>_<A|B>.txt (one file per run).

Design rules
* Persona inputs are ONLY the human's profile answers (asked before the game). Human choices, estimates,
  post-game answers and the human's condition are never put into a prompt.
* The A and B prompts of a persona are identical except for the URL, and neither mentions fare visibility,
  the hypotheses or the other condition.
* Run each prompt in a NEW conversation.

Usage: python analysis/make_agent_prompts.py <participants_live_*.csv>
"""
import math
import os
import sys

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
PARTICIPANTS = sys.argv[1]

ROLE = {
    'MIT staff or faculty': 'a member of staff or faculty at MIT',
    'Sloan Fellow': 'an MIT Sloan Fellow (a mid-career master’s student)',
    'MBA student': 'an MBA student at MIT',
    'Other MIT student': 'a student at MIT',
    'Other': None,
    'Prefer not to say': None,
}


def blank(v):
    return v is None or (isinstance(v, float) and math.isnan(v)) or str(v).strip() == ''


def fmt_time(m):
    m = int(m)
    h, mi = divmod(m, 60)
    suffix = 'a.m.' if h < 12 else 'p.m.'
    h12 = h % 12 or 12
    return f'{h12}:{mi:02d} {suffix}'


def persona_text(r):
    work = r.profile_work_experience
    current = work == 'I currently work full-time'
    never = work == 'I have never worked full-time'
    past = not current and not never

    # --- short narrative (who you are) ---
    bits = []
    age = r.profile_age_band
    role = ROLE.get(r.profile_current_role)
    who = 'You are '
    if not blank(age) and age != 'Prefer not to say':
        who += f'in the {age} age group'
        if role:
            who += f' and you are {role}'
    elif role:
        who += role
    else:
        who = 'You are an adult'
    bits.append(who + '.')
    region = r.profile_job_region
    where = '' if blank(region) or region == 'Prefer not to say' else f' in the region {region}'
    if current:
        bits.append(f'You currently work full-time{where}. Your commuting answers are about that job.')
    elif past:
        bits.append(f'You previously worked full-time{where}, most recently {str(r.profile_last_fulltime).lower()}. '
                    'Your commuting answers are about that most recent full-time job.')
    else:
        bits.append(f'You have never worked full-time. You live in the region {region}' if where else 'You have never worked full-time')
        bits[-1] += ', and your commuting answers are about going to your workplace or campus.' if where else '. Your commuting answers are about going to your workplace or campus.'
    narrative = ' '.join(bits)

    # --- exact answers for the profile questions, in the order the survey asks them ---
    place = 'workplace or campus' if never else 'workplace'
    did = 'did' if past else 'do'
    a = []
    a.append(('Which best describes your work experience?', work))
    if past:
        a.append(('When did you last work full-time?', r.profile_last_fulltime))
    a.append((f'In a typical week, how many days {did} you go to your {place}?', r.profile_office_days_per_week))
    a.append((f'{"Could" if past else "Can"} you choose which days to go to your {place}?', r.profile_choose_office_days))
    a.append((f'How {did} you usually get there?', r.profile_commute_mode))
    a.append((f'About how long {"was" if past else "is"} your typical one-way commute, door to door?', r.profile_commute_time_band))
    a.append((f'How flexible {"was" if past else "is"} the time you start{"ed" if past else ""} work{" or classes" if never else ""}?',
              r.profile_start_time_flexibility))
    a.append((f'{"Did" if past else "Do"} morning responsibilities fix when you {"could" if past else "can"} leave home?', r.profile_morning_constraint))
    dep = 'No regular time' if blank(r.profile_usual_departure_min) else fmt_time(r.profile_usual_departure_min)
    a.append((f'What time {did} you usually leave home?', dep))
    if not never:
        a.append((f'Who {"paid" if past else "pays"} for your commuting?', 'Not sure' if blank(r.profile_commute_payer) else r.profile_commute_payer))
    a.append((f'How {did} you usually pay for public transit?', r.profile_transit_payment))
    a.append((f'{"Did" if past else "Do"} you know the fare for one trip on your usual commute?', r.profile_knew_fare))
    spend = 'Don’t know (tick the “Don’t know” box)' if blank(r.profile_monthly_commute_spend_cents) \
        else f'${int(round(float(r.profile_monthly_commute_spend_cents) / 100))}'
    a.append((f'About how much {"did" if past else "does"} commuting cost in total per month?', spend))
    a.append(('Which best describes you now?', r.profile_current_role))
    a.append(('Where do you live?' if never else f'Where {"was" if past else "is"} that job located?', r.profile_job_region))
    a.append(('Your age group', r.profile_age_band))
    answers = '\n'.join(f'- {q} → **{v}**' for q, v in a)
    return narrative, answers


TEMPLATE = """You are taking part in a short online research survey about commuting, as a specific person (a "persona"). Stay in this role from start to finish and make every decision the way this person would.

## Who you are
{narrative}

## Your answers to the commuting questions at the start
The survey begins with questions about your real commute. Choose exactly these answers (the wording on screen may differ slightly):
{answers}

## What to do
1. Open this link in the browser: {url}
2. Read the first page and press **Start**. (This is a simulated run, so the page asks for no age confirmation or consent.)
3. Answer the commuting questions with the answers above.
4. Then play the game. Read every screen carefully, as a real participant would, and follow its instructions.
   - On each day, choose the option this person would really pick in that situation, weighing their schedule, comfort and money the way they would. There are no right or wrong answers.
   - Answer the questions after the game from this person's point of view and from memory of what you saw. If you are asked whether you have taken part in this survey before, answer **No**.
5. Use only the survey's own buttons and fields. Do not change the web address, open other pages or tabs, search the web, or use a calculator or other tools.
6. The survey is finished when you see a page that says **Thank you!**. Then reply only with: DONE {persona}
"""


def main():
    p = pd.read_csv(PARTICIPANTS)
    urls = pd.read_csv(os.path.join(HERE, 'agent_urls.csv'))
    df = urls.merge(p, left_on='human_participant_id', right_on='participant_id', how='left', validate='one_to_one')
    assert df.participant_id.notna().all(), 'every persona must match a human participant'
    rows = []
    outdir = os.path.join(HERE, 'agent_prompts')
    os.makedirs(outdir, exist_ok=True)
    for r in df.itertuples(index=False):
        narrative, answers = persona_text(r)
        for cond in ('A', 'B'):
            url = getattr(r, f'url_{cond}')
            text = TEMPLATE.format(narrative=narrative, answers=answers, url=url, persona=r.persona)
            rows.append({'persona': r.persona, 'condition': cond, 'seed': r.seed_x if hasattr(r, 'seed_x') else r.seed,
                         'url': url, 'prompt': text})
            with open(os.path.join(outdir, f'{r.persona}_{cond}.txt'), 'w', encoding='utf-8') as f:
                f.write(text)
    pd.DataFrame(rows).to_csv(os.path.join(HERE, 'agent_prompts.csv'), index=False, encoding='utf-8-sig')
    print(f'{len(rows)} prompts written for {len(df)} personas')


if __name__ == '__main__':
    main()
