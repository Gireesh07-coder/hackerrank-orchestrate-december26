"""Research helper (read-only): compact evidence dump for one case. Usage: python3 casedump.py case_ID"""
import sqlite3, csv, sys, os
D = os.path.join(os.path.dirname(__file__), '..', '..', 'dataset') + '/'
def q(db, sql, a=()):
    c = sqlite3.connect(f'file:{D}{db}.sqlite?mode=ro', uri=True); c.row_factory = sqlite3.Row
    return [dict(r) for r in c.execute(sql, a)]
REQ = {}
for f in ['sample_marketing_requests.csv', 'marketing_requests.csv']:
    for r in csv.DictReader(open(D + f, encoding='utf-8')): REQ[r['case_id']] = r
def dump(cid, show_ads=True):
    r = REQ[cid]; asof = r['as_of']
    print(f"== {cid} {r['campaign_id']} as_of={asof} deadline={r['decision_deadline']} budget={r['budget_usd']} obj={r['objective']} val={r['outcome_value_usd']} inc={r['incentive_cost_usd']} sec={r['secondary_metric']} {r['secondary_operator']} {r['secondary_limit_pct']} event={r['success_event']}")
    print('Q:', r['question'])
    ads = set()
    for s in q('case_scopes', 'select * from case_scopes where case_id=?', (cid,)):
        print(f"SCOPE {s['scope_id']} elig={s['eligible']} cap={s['max_spend_usd']} | {s['country']}/{s['region']} {s['audience']} | {s['platform']}/{s['channel']} {s['device']}/{s['os']} {s['language']} {s['age_band']}")
        for l in q('ad_limits', 'select * from ad_limits where scope_id=? order by effective_on', (s['scope_id'],)):
            fut = ' FUTURE' if (l['effective_on'] > asof or l['reported_on'] > asof) else ''
            print(f"  LIMIT {l['limit_id']} {l['ad_id']} max={l['max_spend_usd']} cap_units={l['remaining_capacity']} eff={l['effective_on']} rep={l['reported_on']}{fut} :: {l['reason']}")
        for d in q('delivery_report', 'select * from delivery_report where scope_id=? order by delivery_date', (s['scope_id'],)):
            ads.add(d['ad_id'])
            print(f"  DELIV {d['delivery_id']} {d['ad_id']} {d['delivery_date']} spend={d['spend_usd']} imp={d['impressions']} clk={d['clicks']} int={d['interactions']} vs={d['video_starts']}")
            for o in q('outcome_reports', 'select * from outcome_reports where delivery_id=? order by reported_on', (d['delivery_id'],)):
                fut = ' POST' if o['reported_on'] > asof else ''
                print(f"    OUT {o['report_id']} {o['stage']} {o['event']}={o['count']} rep={o['reported_on']} settles={o['settles_on']}{fut} :: {o['measurement_definition'] or ''}")
            for o in q('secondary_reports', 'select * from secondary_reports where delivery_id=? order by reported_on', (d['delivery_id'],)):
                fut = ' POST' if o['reported_on'] > asof else ''
                print(f"    SEC {o['report_id']} {o['metric']} {o['numerator']}/{o['denominator']} w={o['window_days']} rep={o['reported_on']} settles={o['settles_on']}{fut}")
            for o in q('video_segment_metrics', 'select * from video_segment_metrics where delivery_id=?', (d['delivery_id'],)):
                print(f"    VSEG {o['segment_report_id']} {o['segment_start_ms']}-{o['segment_end_ms']} pb {o['playbacks_at_start']}->{o['playbacks_at_end']} cta={o['cta_clicks']} rep={o['reported_on']}")
            for o in q('ab_tests', 'select * from ab_tests where delivery_id=?', (d['delivery_id'],)):
                print(f"    AB {o['comparison_id']} {o['arm_id']} rep={o['reported_on']} :: CHANGED: {o['changed_element']} || FIXED: {o['held_fixed']} || ASSIGN: {o['assignment_method']}")
    if show_ads:
        for a in q('ads', 'select * from ads where campaign_id=?', (r['campaign_id'],)):
            if a['ad_id'] in ads or a['ad_id'] in r['question'] or a['ad_source'] == 'peer':
                print(f"AD {a['ad_id']} [{a['ad_source']}/{a['brand']}] cta={a['cta']} media={a['media_path']} :: {a['ad_copy']}")
if __name__ == '__main__':
    for c in sys.argv[1:]: dump(c); print()
