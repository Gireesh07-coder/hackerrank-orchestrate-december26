"""Research probe (read-only, NOT the agent): compares allocation variants to measure how much each
data-level rule changes decisions. v0 = sample rule with naive 'latest visible report' and 'any limit reported by as_of';
v1 = v0 + outcome-report qualification filter + limit time-series (effective_on <= as_of, latest effective wins).
Question-text rules are NOT applied here; cases needing them are flagged by case_features.py families.
Usage: python3 allocation_probe.py [sample|scored]"""
import csv, json, sys, re, collections
from casedump import q, D

NONQUAL = re.compile(r'Operational dashboard export|Dashboard placeholder|planning attribution|Qualification review still open|Migration reconciliation pending', re.I)

def pick_outcome(rows, asof, strict):
    vis = [o for o in rows if o['reported_on'] <= asof]
    if strict:
        vis = [o for o in vis if not (o['measurement_definition'] and NONQUAL.search(o['measurement_definition']) and o['count'] is not None)]
    return max(vis, key=lambda o: o['reported_on']) if vis else None

def solve(r, strict=True):
    cid, asof, budget = r['case_id'], r['as_of'], float(r['budget_usd'])
    op, lim, obj = r['secondary_operator'], float(r['secondary_limit_pct']), r['objective']
    val = float(r['outcome_value_usd']) if r['outcome_value_usd'] else None
    scopes = q('case_scopes', 'select * from case_scopes where case_id=? and eligible=1', (cid,))
    room = {s['scope_id']: (s['max_spend_usd'] if s['max_spend_usd'] is not None else float('inf')) for s in scopes}
    cands, metrics = [], []
    for s in scopes:
        dels = q('delivery_report', 'select * from delivery_report where scope_id=? and delivery_date<=?', (s['scope_id'], asof))
        lims = q('ad_limits', 'select * from ad_limits where scope_id=? and reported_on<=?', (s['scope_id'], asof))
        if strict:
            lims = [l for l in lims if l['effective_on'] <= asof]
            lims.sort(key=lambda l: (l['effective_on'], l['reported_on']))
        L = {}
        for l in lims: L[l['ad_id']] = l  # last wins
        by_ad = collections.defaultdict(list)
        for d in dels: by_ad[d['ad_id']].append(d)
        for ad, ds in by_ad.items():
            spend = out = num = den = 0; pend = False; outpend = False
            for d in ds:
                o = pick_outcome(q('outcome_reports', 'select * from outcome_reports where delivery_id=? and event=? and stage="outcome"', (d['delivery_id'], r['success_event'])), asof, strict)
                if o is None or o['count'] is None: outpend = True; continue
                spend += d['spend_usd']; out += o['count']
                sv = [x for x in q('secondary_reports', 'select * from secondary_reports where delivery_id=? and metric=? and reported_on<=?', (d['delivery_id'], r['secondary_metric'], asof))]
                sv = max(sv, key=lambda x: x['reported_on']) if sv else None
                if sv is None or sv['numerator'] is None: pend = True
                else: num += sv['numerator']; den += sv['denominator']
            if outpend or out == 0:
                metrics.append((ad, s['scope_id'], None, None, None)); continue
            rate = 100 * num / den if den and not pend else None
            ok = None if rate is None else (rate <= lim + 1e-9 if op == '<=' else rate >= lim - 1e-9)
            score = -(out * val - spend) / spend if (obj == 'net_value' and val) else (-(out / spend) if obj == 'max_confirmed_outcomes' else spend / out)
            metrics.append((ad, s['scope_id'], round(spend / out, 2), rate and round(rate, 2), ok))
            cap = float('inf')
            if ad in L: cap = L[ad]['max_spend_usd'] if L[ad]['max_spend_usd'] is not None else cap
            if ok: cands.append((score, ad, s['scope_id'], cap))
    cands.sort(); left = budget; alloc = []
    for score, ad, sc, cap in cands:
        amt = min(cap, left, room[sc])
        if amt <= 0 or amt == float('inf'): continue
        alloc.append((ad, sc, round(amt, 2))); room[sc] -= amt; left -= amt
    return sorted(alloc), round(left, 2), metrics

if __name__ == '__main__':
    which = sys.argv[1] if len(sys.argv) > 1 else 'scored'
    rows = list(csv.DictReader(open(D + ('sample_marketing_requests.csv' if which == 'sample' else 'marketing_requests.csv'), encoding='utf-8')))
    diff = []; res = {}
    for r in rows:
        a0, u0, _ = solve(r, strict=False); a1, u1, m1 = solve(r, strict=True)
        res[r['case_id']] = {'v0': [a0, u0], 'v1': [a1, u1]}
        if (a0, u0) != (a1, u1): diff.append(r['case_id'])
    if which == 'sample':
        exp = {o['case_id']: o for o in csv.DictReader(open(D + 'sample_output.csv', encoding='utf-8'))}
        ok = sum(1 for c, v in res.items() if sorted((x['ad_variant_id'], x['scope']['scope_id'], float(x['allocation_usd'])) for x in json.loads(exp[c]['allocations_json'])) == v['v1'][0])
        print('v1 sample allocation match', ok, '/', len(res))
    print('cases where data-level rules change allocation (v0 != v1):', len(diff)); print(' '.join(diff))
    json.dump(res, open(__file__.replace('.py', f'_{which}.json'), 'w'))
