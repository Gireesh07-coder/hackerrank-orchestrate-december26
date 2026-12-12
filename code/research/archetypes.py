"""Research helper: maps question families + evidence traps to business-logic archetypes (A1-A10).
Reads case_features.json and allocation_probe_scored.json; writes case_archetypes.json and prints overlap stats."""
import json, collections, os
H = os.path.dirname(os.path.abspath(__file__))
F = json.load(open(os.path.join(H, 'case_features.json')))
P = json.load(open(os.path.join(H, 'allocation_probe_scored.json')))
CREATIVE_UNCLASSIFIED = {'case_52','case_58','case_75','case_101','case_103','case_107','case_161','case_162','case_164','case_188','case_219','case_236','case_237','case_275','case_303','case_323','case_355','case_412','case_426','case_433','case_449','case_457','case_459','case_513','case_541','case_565','case_570','case_596','case_614','case_625','case_638','case_639','case_640','case_641'}
def arche(f):
    fam, c = set(f['families']), f['case_id']; a = set()
    a.add('A1_ranked_capped_allocation')  # every case needs the base rule
    if f['limit_series'] or f['limit_published_before_effective'] or f['limit_zero'] or 'shared_cap_dated' in fam or 'operating_cutoff_spend' in fam:
        a.add('A2_time_varying_and_shared_caps')
    if (f['superseded_success_series'] or f['post_cutoff_outcome'] or f['measurement_defs'] or f['pending_outcome_eligible']
            or fam & {'deck_vs_delivery', 'funnel_vs_final', 'min_outcomes_commit', 'conditional_followup_zero'}):
        a.add('A3_outcome_record_qualification')
    if fam & {'full_budget_alternatives', 'signed_contribution_terms', 'bundle_overlap'} or 'indivisible' in f['limit_reason_terms']:
        a.add('A4_discrete_booking_choice')
    if f['n_ab']:
        a.add('A5_experiment_interpretation')
    if fam & {'placement_review_compliance', 'creative_live_today'} or 'creative_condition' in f['limit_reason_terms'] or c in {'case_75','case_101','case_103','case_162','case_188','case_236','case_237','case_303','case_513','case_570','case_614','case_625','case_638','case_639'}:
        a.add('A6_creative_compliance_gate')
    if fam & {'test_pricing', 'rollout_plus_test'} or c in {'case_426', 'case_433', 'case_459'}:
        a.add('A7_test_design_feasibility')
    if fam & {'past_report_benchmark', 'peer_engagement_target', 'reference_extract'} or c == 'case_275':
        a.add('A8_benchmark_validity')
    if f['operator'] == '>=' or fam & {'audited_rate_floor', 'worst_case_rate', 'settled_hist_secondary'} or f['pending_secondary_eligible']:
        a.add('A9_secondary_limit_special')
    if 'conditional_followup_zero' in fam or f['zero_outcomes_eligible']:
        a.add('A10_conditional_followup')
    return sorted(a)
NOT_SAMPLE_RULE = {'A4_discrete_booking_choice', 'A6_creative_compliance_gate'}
out = {}
for f in F:
    a = arche(f); fam = set(f['families'])
    needs_text = bool(fam & {'shared_cap_dated','full_budget_alternatives','signed_contribution_terms','bundle_overlap','worst_case_rate','audited_rate_floor','test_pricing','placement_review_compliance'}) or 'A6_creative_compliance_gate' in a or 'A4_discrete_booking_choice' in a
    alloc, unalloc = P[f['case_id']]['v1']
    out[f['case_id']] = {'archetypes': a, 'sample_rule_insufficient': needs_text or bool(set(a) & NOT_SAMPLE_RULE),
                         'low_evidence': (not alloc) or f['pending_outcome_eligible'] or f['zero_outcomes_eligible'] or f['pending_secondary_eligible'],
                         'probe_alloc': alloc, 'probe_unalloc': unalloc}
json.dump(out, open(os.path.join(H, 'case_archetypes.json'), 'w'), indent=0)
if __name__ == '__main__':
    cnt = collections.Counter(x for v in out.values() for x in v['archetypes'])
    for k, v in sorted(cnt.items()): print(k, v)
    print('archetypes per case (excluding A1)', sorted(collections.Counter(len(v['archetypes']) - 1 for v in out.values()).items()))
    pair = collections.Counter()
    for v in out.values():
        xs = [x for x in v['archetypes'] if x != 'A1_ranked_capped_allocation']
        for i in range(len(xs)):
            for j in range(i + 1, len(xs)): pair[(xs[i][:3], xs[j][:3])] += 1
    print('top co-occurrences', pair.most_common(15))
    print('sample rule insufficient', sum(v['sample_rule_insufficient'] for v in out.values()))
    print('low evidence', sum(bool(v['low_evidence']) for v in out.values()))
    for k in sorted(cnt):
        print(k, ' '.join(c for c, v in out.items() if k in v['archetypes']) if k != 'A1_ranked_capped_allocation' else '(all 500)')
    print('ONLY_A1', ' '.join(c for c, v in out.items() if v['archetypes'] == ['A1_ranked_capped_allocation']))
    print('LOW_EVIDENCE', ' '.join(c for c, v in out.items() if v['low_evidence']))
