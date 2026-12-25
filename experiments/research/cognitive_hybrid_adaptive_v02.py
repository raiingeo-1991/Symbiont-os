"""40-case labelled comparison of current and evidence-gap SCE routing.
Research-only: real KnowledgeStore/GraphView/Strategies; no production writes.
"""
from pathlib import Path
import sys, tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.sce.store import KnowledgeStore
from core.sce.config import Config
from core.sce.strategies import Strategies, Context
from core.sce.view import GraphView

STRATEGIES = ('contradictions','assumptions','patterns','causal','thought_experiment','backward','associative')

def add_concept(s,k): return s.concept(k,k.upper())['concept_id']
def add_link(s, ids, a,b, causal=False, roots=('r1',), conflict=False):
    link=s.link(ids[a], 'causes' if causal else 'associated', ids[b], causal=causal)
    for i,root in enumerate(roots):
        s.add_evidence(link['record_id'],'support',f'{root}-{a}-{b}-{i}',root_source_id=root,source_kind='owner')
    if conflict: s.add_evidence(link['record_id'],'counter',f'counter-{a}-{b}',root_source_id='counter',source_kind='document')
    return link

def current(v,f):
    ls=v.links_of(f,usable_only=False)
    conflict=any(x.status=='CONFLICT' for x in ls)
    single=any(x.observations>=2 and len(x.roots)==1 for x in ls)
    repeated=any(x.observations>=2 and not x.established for x in ls)
    out=any(x.causal and x.a==f for x in ls); inc=any(x.causal and x.b==f for x in ls)
    seq=[]
    if single: seq.append('assumptions')
    if conflict: seq.append('contradictions')
    else:
        if repeated: seq.append('patterns')
        if out:
            chain=any(x.causal and x.a==f and any(y.causal and y.a==x.b for y in v.links.values()) for x in ls)
            seq.append('causal' if chain else 'thought_experiment')
        if inc and len(seq)<3: seq.append('backward')
        if not seq and len(ls)>=2: seq.append('associative')
    return list(dict.fromkeys(seq))[:3]

def adaptive(v,f):
    ls=v.links_of(f,usable_only=False); gaps=[]
    if any(x.status=='CONFLICT' for x in ls): gaps.append((0,'contradictions'))
    if any(x.observations>=2 and len(x.roots)==1 for x in ls): gaps.append((1,'assumptions'))
    if any(x.observations>=2 and not x.established and x.usable for x in ls): gaps.append((2,'patterns'))
    out=[x for x in ls if x.causal and x.a==f]; inc=[x for x in ls if x.causal and x.b==f]
    if out:
        chain=any(x.causal and x.a==f and any(y.causal and y.a==x.b for y in v.links.values()) for x in out)
        gaps.append((3,'causal' if chain else 'thought_experiment'))
    if inc: gaps.append((4,'backward'))
    # Associative needs a two-edge path through a neighbour, not two direct edges.
    has_two_hop=False
    for first in ls:
        if first.causal or not first.usable or len(first.roots)<2: continue
        mid=first.b if first.a==f else first.a
        for second in v.links_of(mid, usable_only=True):
            if second.causal or not second.usable or len(second.roots)<2: continue
            other=second.b if second.a==mid else second.a
            if other!=f and not v.connected(f,other):
                has_two_hop=True; break
        if has_two_hop: break
    if has_two_hop: gaps.append((5,'associative'))
    return list(dict.fromkeys(n for _,n in sorted(gaps)))[:3]

def build(s, ids, family, variant):
    # Expected strategy labels encode the evidence gap intentionally planted.
    if family=='conflict_plus_causal':
        add_link(s,ids,'a','b',roots=('r1','r2'),conflict=True)
        add_link(s,ids,'a','c',True); add_link(s,ids,'c','d',True)
        return 'a', {'contradictions','causal'}
    if family=='conflict_only':
        add_link(s,ids,'a','b',roots=('r1','r2'),conflict=True)
        return 'a', {'contradictions'}
    if family=='single_source':
        add_link(s,ids,'a','b',roots=('r1','r1'))
        return 'a', {'assumptions','patterns'}
    if family=='independent_sources':
        add_link(s,ids,'a','b',roots=('r1','r2'))
        return 'a', set()
    if family=='causal_forward':
        add_link(s,ids,'a','b',True); add_link(s,ids,'b','c',True)
        return 'a', {'causal'}
    if family=='causal_incoming':
        add_link(s,ids,'b','a',True); add_link(s,ids,'c','b',True)
        return 'b', {'backward','thought_experiment'}
    if family=='causal_single':
        add_link(s,ids,'a','b',True)
        return 'a', {'thought_experiment'}
    if family=='isolated_noise':
        add_link(s,ids,'b','c',True); add_link(s,ids,'c','d',True)
        return 'a', set()
    if family=='sparse_association':
        add_link(s,ids,'a','b',roots=('r1','r2')); add_link(s,ids,'b','c',roots=('r3','r4'))
        return 'a', {'associative'}
    if family=='conflict_and_incoming':
        add_link(s,ids,'a','b',roots=('r1','r2'),conflict=True)
        add_link(s,ids,'c','a',True); add_link(s,ids,'d','c',True)
        return 'a', {'contradictions','backward'}
    raise ValueError(family)

def score(pred, truth):
    tp=len(pred & truth); fp=len(pred-truth); fn=len(truth-pred)
    p=tp/(tp+fp) if tp+fp else (1.0 if not truth else 0.0)
    r=tp/(tp+fn) if tp+fn else 1.0
    return tp,fp,fn,p,r

def main():
    families=['conflict_plus_causal','conflict_only','single_source','independent_sources','causal_forward','causal_incoming','causal_single','isolated_noise','sparse_association','conflict_and_incoming']
    records=[]
    with tempfile.TemporaryDirectory() as td:
        for fam in families:
            for i in range(4):
                root=Path(td)/f'{fam}_{i}'; root.mkdir()
                s=KnowledgeStore(root/'knowledge.jsonl'); ids={k:add_concept(s,k) for k in 'abcd'}
                focus,truth=build(s,ids,fam,i)
                # Add irrelevant non-causal noise to half the cases. It must not create a focus route.
                if i%2:
                    add_link(s,ids,'b','d',roots=(f'decoy-{i}',))
                v=GraphView(s); c=current(v,ids[focus]); a=adaptive(v,ids[focus])
                st=Strategies(s,Config(s))
                def run(route):
                    out=[]
                    for name in route: out.extend(st.get(name).run(Context(v,ids[focus])))
                    return out
                co,ao=run(c),run(a)
                cp=set(c); ap=set(a)
                records.append((fam,i,truth,cp,ap,len(co),len(ao)))
    print('CASES',len(records))
    for name in ('current','adaptive'):
        vals=[]
        for _,_,truth,cp,ap,_,_ in records: vals.append(score(cp if name=='current' else ap,truth))
        tp=sum(x[0] for x in vals); fp=sum(x[1] for x in vals); fn=sum(x[2] for x in vals)
        precision=tp/(tp+fp) if tp+fp else 1; recall=tp/(tp+fn) if tp+fn else 1
        f1=2*precision*recall/(precision+recall) if precision+recall else 0
        print(f'{name}: TP={tp} FP={fp} FN={fn} precision={precision:.3f} recall={recall:.3f} F1={f1:.3f}')
    for fam in families:
        subset=[r for r in records if r[0]==fam]
        print(f'{fam:24} expected={sorted(subset[0][2])} current={sorted(subset[0][3])} adaptive={sorted(subset[0][4])} outputs={sum(r[5] for r in subset)}/{sum(r[6] for r in subset)}')
    for fam,i,truth,cp,ap,_,_ in records:
        if ap-truth or truth-ap: print('MISMATCH',fam,i,'expected',sorted(truth),'adaptive',sorted(ap))
    # Verify owner-disabled behaviour through config is not changed by routing; routing itself only proposes names.
    # Explicit owner-control check: a disabled strategy is filtered before execution.
    with tempfile.TemporaryDirectory() as td:
        p=Path(td); s=KnowledgeStore(p/'knowledge.jsonl'); ids={k:add_concept(s,k) for k in 'abcd'}
        focus,_=build(s,ids,'conflict_plus_causal',0); cfg=Config(s); cfg.set('strategy.causal.active',False,by='owner',reason='experiment owner-control check')
        st=Strategies(s,cfg); v=GraphView(s); proposed=adaptive(v,ids[focus]); active=[n for n in proposed if st.is_active(n)]
        assert 'causal' in proposed and 'causal' not in active and 'contradictions' in active
        print('owner-disabled strategy check: PASS (causal filtered; contradictions retained)')
    print('NOTE: precision/recall score routing eligibility against planted labels, not truth of generated insights. Synthetic cases share the same graph rules as the router; results are a controlled regression signal, not independent validation.')
if __name__=='__main__': main()
