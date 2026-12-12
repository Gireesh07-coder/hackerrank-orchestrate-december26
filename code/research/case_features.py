"""Research helper (read-only): per-case question-family and evidence-trap features for all scored requests.
Writes case_features.json next to this file. Usage: python3 case_features.py"""
import re, json, csv, collections, os
from casedump import q, D

FAMILIES = [  # (id, regex on question) -- question-intent families (wording), mapped to logic archetypes in the report
 ('past_report_benchmark', r'A past campaign report looks stronger'),
 ('peer_engagement_target', r'Can we use .+ to set an engagement target'),
 ('min_outcomes_commit', r'Require at least \d+ confirmed outcomes'),
 ('deck_vs_delivery', r'latest performance deck credits one creative'),
 ('shared_cap_dated', r'The shared cap covers'),
 ('operating_cutoff_spend', r'Which additional spend can we actually use'),
 ('single_edit_claim', r'credits a single creative edit'),
 ('placement_review_compliance', r'under the placement review|Placement approval requires'),
 ('conditional_followup_zero', r'only if the current cohort has a settled count of zero'),
 ('funnel_vs_final', r'The client asks why .+ disagree'),
 ('ab_report_review', r'Review the A/B report'),
 ('signed_contribution_terms', r'signed contribution terms published and effective'),
 ('full_budget_alternatives', r'full-budget alternatives|Book at most one complete block|No partial blocks|indivisible'),
 ('bundle_overlap', r'bundle overlaps|Buy each option at most once'),
 ('test_pricing', r'requires at least \$[\d.]+ of media per arm|price the test|Price the .+ experiment|per arm|setup fee|signed .*quote'),
 ('audited_rate_floor', r'audited rate must be at least'),
 ('settled_hist_secondary', r'settled historical secondary rate'),
 ('worst_case_rate', r'worst-case|at most one misroute|zero live-mode misroutes'),
 ('which_creative_earns', r'Which creative earns the next'),
 ('most_efficient_delivery', r'most efficient qualified delivery'),
 ('split_two_markets', r'How should we split \$[\d.]+ across the two approved markets'),
 ('commit_last_today', r'Can we commit the last'),
 ('rollout_plus_test', r'fund the approved rollout placements|Give the current rollout allocation'),
 ('creative_live_today', r'Decide what can go live today|cite the specific timestamp'),
 ('two_arms_report', r'Report both completed arms'),
 ('apply_edit_before_flight', r'apply the proposed creative edit'),
 ('language_arms', r'Spanish|English and Spanish|language'),
 ('reference_extract', r'reference extract'),
]

def features(r):
    cid, asof, dl = r['case_id'], r['as_of'], r['decision_deadline']
    f = {'case_id': cid, 'campaign_id': r['campaign_id'], 'objective': r['objective'], 'operator': r['secondary_operator'],
         'budget': float(r['budget_usd']), 'has_outcome_value': bool(r['outcome_value_usd']), 'has_incentive': bool(r['incentive_cost_usd'])}
    f['families'] = [k for k, rx in FAMILIES if re.search(rx, r['question'])]
    scopes = q('case_scopes', 'select * from case_scopes where case_id=?', (cid,))
    el = [s for s in scopes if s['eligible'] == 1]
    f['n_scopes'], f['n_eligible'] = len(scopes), len(el)
    f['eligible_uncapped'] = any(s['max_spend_usd'] is None for s in el)
    f['sum_eligible_caps'] = sum(s['max_spend_usd'] or 0 for s in el)
    f['caps_below_budget'] = (not f['eligible_uncapped']) and f['sum_eligible_caps'] < f['budget']
    # look-alike ineligible scope: same region as an eligible scope
    er = {s['region'] for s in el}
    f['lookalike_ineligible'] = any(s['eligible'] == 0 and s['region'] in er for s in scopes)
    sids = [s['scope_id'] for s in scopes]; ph = ','.join('?' * len(sids))
    dels = q('delivery_report', f'select * from delivery_report where scope_id in ({ph})', sids)
    dids = [d['delivery_id'] for d in dels]; ph2 = ','.join('?' * len(dids)) or "''"
    eld = {d['delivery_id'] for d in dels if d['scope_id'] in {s['scope_id'] for s in el}}
    pairs = collections.Counter((d['scope_id'], d['ad_id']) for d in dels)
    f['multi_delivery_pair'] = any(v > 1 for v in pairs.values())
    outs = q('outcome_reports', f'select * from outcome_reports where delivery_id in ({ph2})', dids)
    secs = q('secondary_reports', f'select * from secondary_reports where delivery_id in ({ph2})', dids)
    succ = [o for o in outs if o['event'] == r['success_event']]
    f['post_cutoff_outcome'] = any(o['reported_on'] > asof for o in outs)
    f['post_cutoff_secondary'] = any(o['reported_on'] > asof for o in secs)
    f['superseded_success_series'] = any(v > 1 for v in collections.Counter((o['delivery_id']) for o in succ if o['reported_on'] <= asof).values())
    # pending at cutoff: latest visible success/secondary report is pending
    def latest_vis(rows, key):
        b = {}
        for o in rows:
            if o['reported_on'] <= asof and (o[key] not in b or o['reported_on'] > b[o[key]]['reported_on']): b[o[key]] = o
        return b
    ls = latest_vis(succ, 'delivery_id'); lsec = latest_vis([s for s in secs if s['metric'] == r['secondary_metric']], 'delivery_id')
    f['pending_outcome_eligible'] = any(v['count'] is None and k in eld for k, v in ls.items())
    f['pending_secondary_eligible'] = any(v['numerator'] is None and k in eld for k, v in lsec.items())
    f['pending_settles_after_deadline'] = any((v['settles_on'] or '') > dl for v in list(ls.values()) + list(lsec.values()) if v.get('settles_on'))
    f['missing_success_report_eligible'] = any(d not in ls for d in eld)
    f['missing_secondary_eligible'] = any(d not in lsec for d in eld)
    f['zero_denominator'] = any(v['denominator'] == 0 for v in lsec.values())
    f['zero_outcomes_eligible'] = any(v['count'] == 0 and k in eld for k, v in ls.items())
    defs = collections.Counter()
    for o in outs:
        if o['measurement_definition'] and o['reported_on'] <= asof:
            m = o['measurement_definition']
            for key, rx in [('placeholder', 'placeholder'), ('incomplete_day', 'incomplete'), ('review_open', 'review still open'),
                            ('final_reconciled', 'Final unique'), ('replacing_snapshot', 'replacing'), ('pilot_final', 'randomized placement pilot'),
                            ('peer_next_step', 'peer exercise'), ('outbound_clicks', 'outbound clicks'), ('signed', 'Signed')]:
                if re.search(rx, m, re.I): defs[key] += 1
    f['measurement_defs'] = sorted(defs)
    lims = q('ad_limits', f'select * from ad_limits where scope_id in ({ph})', sids)
    f['n_limits'] = len(lims)
    f['limit_future'] = any(l['effective_on'] > asof or l['reported_on'] > asof for l in lims)
    f['limit_published_before_effective'] = any(l['reported_on'] <= asof < l['effective_on'] for l in lims)
    f['limit_series'] = any(v > 1 for v in collections.Counter((l['scope_id'], l['ad_id']) for l in lims).values())
    f['limit_capacity_units'] = any(l['remaining_capacity'] is not None for l in lims)
    f['limit_zero'] = any(l['max_spend_usd'] == 0 for l in lims)
    reasons = ' | '.join(l['reason'] for l in lims)
    f['limit_reason_terms'] = sorted({k for k, rx in [('contribution', 'ontribution'), ('indivisible', 'indivisible'), ('not_approved_current', 'Not approved for the current'),
                                    ('next_window', 'Next (allocation|booking)'), ('provisional', 'rovisional'), ('backup', 'backup'), ('trial_handoff', 'trial variants'),
                                    ('creative_condition', 'creative|artwork|caption|display|shows|CTA|button|cut|video|image'), ('stock', 'stock|inventory|units')] if re.search(rx, reasons)})
    ab = q('ab_tests', f'select distinct comparison_id, reported_on from ab_tests where delivery_id in ({ph2})', dids)
    f['n_ab'] = len({a['comparison_id'] for a in ab}); f['ab_post_cutoff'] = any(a['reported_on'] > asof for a in ab)
    abarms = q('ab_tests', f'select comparison_id, arm_id, count(*) n from ab_tests where delivery_id in ({ph2}) group by 1,2', dids)
    f['ab_pooled_arm'] = any(a['n'] > 1 for a in abarms)
    f['has_video_segments'] = bool(q('video_segment_metrics', f'select 1 from video_segment_metrics where delivery_id in ({ph2}) limit 1', dids))
    refs = re.findall(r'delivery_\d+', r['question']); f['question_delivery_refs'] = refs
    if refs:
        rs = q('delivery_report', f"select * from delivery_report where delivery_id in ({','.join('?'*len(refs))})", refs)
        for x in rs:
            sc = q('case_scopes', 'select case_id, eligible from case_scopes where scope_id=?', (x['scope_id'],))[0]
            x['cid'], x['el'] = sc['case_id'], sc['eligible']
            x['same_case'] = sc['case_id'] == cid
        f['ref_delivery_kind'] = sorted({('peer' if x['cid'] is None else (('own' if x['same_case'] else 'other_case') + ('_ineligible' if x['el'] == 0 else '_eligible'))) for x in rs})
    f['question_ad_refs'] = sorted(set(re.findall(r'ad_\d+', r['question'])))
    f['question_dates'] = sorted(set(re.findall(r'20\d\d-\d\d-\d\d', r['question'])))
    f['question_dates_after_asof'] = any(d > asof for d in f['question_dates'])
    return f

if __name__ == '__main__':
    rows = list(csv.DictReader(open(D + 'marketing_requests.csv', encoding='utf-8')))
    out = [features(r) for r in rows]
    json.dump(out, open(os.path.join(os.path.dirname(__file__), 'case_features.json'), 'w'), indent=0)
    fam = collections.Counter(x for f in out for x in f['families']); print('families', fam.most_common())
    print('no family', [f['case_id'] for f in out if not f['families']])
    for k in ['eligible_uncapped','caps_below_budget','lookalike_ineligible','multi_delivery_pair','post_cutoff_outcome','post_cutoff_secondary','superseded_success_series','pending_outcome_eligible','pending_secondary_eligible','pending_settles_after_deadline','missing_success_report_eligible','missing_secondary_eligible','zero_denominator','zero_outcomes_eligible','limit_future','limit_published_before_effective','limit_series','limit_capacity_units','limit_zero','ab_pooled_arm','has_video_segments','question_dates_after_asof','has_incentive','has_outcome_value']:
        print(k, sum(1 for f in out if f[k]))
    print('n_ab', collections.Counter(f['n_ab'] for f in out), 'ab_post', sum(f['ab_post_cutoff'] for f in out))
    print('defs', collections.Counter(x for f in out for x in f['measurement_defs']))
    print('reason terms', collections.Counter(x for f in out for x in f['limit_reason_terms']))
    print('ref kinds', collections.Counter(tuple(f.get('ref_delivery_kind', [])) for f in out))
