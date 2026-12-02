"""Topology-informed quadratic surrogate; no AC labels used in fitting."""
from itertools import combinations
import numpy as np
from grid.joint_restoration import actions,split
from grid.multi_action_restoration import evaluate_configuration
from grid.island_restoration import components
from grid.bess_dispatch import discharge_limit

def build(case,failed,resources,hours,budget,max_actions=10,required=()):
    universe=actions(case,failed)
    buses={b["bus_id"]:b["p_kw"] for b in case["bus"]}
    def score(a):
        c,o=split(a)
        t=evaluate_configuration(case,failed,c,o)
        if not t["topology_feasible"]:return -sum(buses.values())
        return t["energized_load_kw"]+sum(min(sum(buses[i] for i in g),sum(discharge_limit(r,hours) for r in resources if r["bus_id"] in g)) for g in components(case,failed,c,o) if case["base"]["slack_bus"] not in g)
    # Retain ties, rank sectionalizers by best single or pair topology score.
    singles={a:score([a]) for a in universe}
    pairs={(a,b):score([a,b]) for a,b in combinations(universe,2)}
    rank={a:singles[a] for a in universe}
    for (a,b),v in pairs.items():
        rank[a]=max(rank[a],v);rank[b]=max(rank[b],v)
    required=sorted(set(map(tuple,required)))
    if not set(required)<=set(universe) or len(required)>max_actions:
        raise ValueError('Incumbent actions must fit in the shortlist')
    # Prioritize feasible-incumbent actions, then remaining ties and topology-ranked actions.
    selected=required+[a for a in sorted(universe,key=lambda a:(a[0]!='close',-rank[a],a)) if a not in required][:max_actions-len(required)]
    base=score([])
    # K dummy variables allow any cardinality <= K.
    n=len(selected)+budget
    linear=np.zeros(n);quad=np.zeros((n,n))
    for i,a in enumerate(selected):linear[i]=-(singles[a]-base)
    for i,j in combinations(range(len(selected)),2):
        a,b=selected[i],selected[j]
        quad[i,j]=-(pairs.get((a,b),pairs.get((b,a)))-singles[a]-singles[b]+base)
    scale=max(1.,float(np.max(np.abs(linear))),float(np.max(np.abs(quad))))
    return selected,linear/scale,quad/scale

def energy(bits,l,q):
    x=np.asarray(bits,dtype=float)
    return float(l@x+x@q@x)

def penalty(l,q,k):
    p=1+2*(np.abs(l).sum()+np.abs(q).sum())
    return l+p*(1-2*k),q+np.triu(np.full(q.shape,2*p),1)

def ising(l,q):
    h=-l.copy()/2
    j=q/4
    h-=(q.sum(axis=0)+q.sum(axis=1))/4
    return h,j
