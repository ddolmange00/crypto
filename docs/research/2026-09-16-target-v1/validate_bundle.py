from pathlib import Path
import json, re
P=Path(__file__).resolve().parent
queue=json.loads((P/'plan_queue.json').read_text())
manifest=json.loads((P/'target_manifest.json').read_text())
legacy=json.loads((P/'legacy_mapping.json').read_text())
ids={t['id'] for t in queue}
assert len(ids)==len(queue)==28
assert sum(t['week']=='W1' for t in queue)==7
assert sum(t['week']=='W2' for t in queue)==17
assert sum(t['week']=='연구' for t in queue)==4
assert len(legacy['open_items'])==30
assert len(legacy['strategies'])==19
assert len(legacy['goals'])==194
assert sum(len(g['undecided']) for g in legacy['goals'])==159
assert all(x['new_ids'] for x in legacy['open_items'])
assert all(set(x['new_ids'])<=ids for x in legacy['open_items'])
assert all(set(t['dependencies'])<=ids for t in queue)
assert all(t['status'].startswith('미완료') for t in queue)
assert sum(r['action']=='스캘핑 주력 제외' for r in legacy['strategies'])==8
seen=set(); visiting=set()
def visit(i):
 if i in visiting: raise AssertionError('dependency cycle: '+i)
 if i in seen: return
 visiting.add(i)
 for dep in next(t for t in queue if t['id']==i)['dependencies']: visit(dep)
 visiting.remove(i);seen.add(i)
for i in ids:visit(i)
s=(P/'plan.html').read_text()
assert '<html lang="ko">' in s
assert not re.search(r'<script[^>]+src=',s)
assert not re.search(r'<link[^>]+href=',s)
payload=re.search(r'<script type="application/json" id="app-data">(.*?)</script>',s,re.S).group(1)
d=json.loads(payload)
assert d['md_all']==(P/'TARGET_STATE.md').read_text()
assert d['plan_md']==(P/'PLAN.md').read_text()
assert manifest['runtime_verified'] is False
assert manifest['legacy_counts']['headline_open']==50
assert (P/'archive/cryptoplan_20260915.html').exists()
assert (P/'archive/COMPLETED_20260915.txt').exists()
print('PASS: documents, 28 tasks, acyclic dependencies, 30 mappings, 19 strategies, 194 goals, 159 open statements.')
print('NOT RUN: repository tests, live runtime, trading simulations, alpha or statistical validation.')
