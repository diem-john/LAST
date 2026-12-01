"""Joint finite-grid restoration search with safe load upper bounds."""
from itertools import product, combinations
from time import perf_counter
from grid.island_restoration import components,island_case
from grid.bess_dispatch import discharge_limit,dispatch_options,optimize_fixed_topology,injected_case
from grid.electrical_feasibility import assess_electrical
from grid.power_flow_validation import compare_power_flow
from grid.multi_action_restoration import evaluate_configuration

def actions(case,failed):
    return [(("open" if b["status"]=="closed" else "close"),b["branch_id"])
            for b in case["branch"] if b["branch_id"] not in failed and
            ((b["status"]=="closed" and b["in_service"]) or b["status"] in {"open","normally_open_tie"})]

def split(a):
    return [i for k,i in a if k=="close"],[i for k,i in a if k=="open"]

def evaluate_joint(case,failed,a,limits,resources,hours,weights=None,steps=20,validate=False):
    weights=weights or {}
    buses={b["bus_id"]:b for b in case["bus"]}
    close,opened=split(a)
    t=evaluate_configuration(case,failed,close,opened)
    if not t["topology_feasible"]:
        return None
    main=optimize_fixed_topology(case,failed,close,opened,limits,resources,hours)
    if not main["electrical_feasible"]:
        return None
    score=sum(buses[i]["p_kw"]*weights.get(i,1.) for i in t["energized_bus_ids"])
    served=t["energized_load_kw"]
    checks=[]
    if validate:
        c,_=injected_case(case,failed,close,opened,resources,[(x["p_kw"],x["q_kvar"]) for x in main["dispatch"]],hours)
        checks.append(compare_power_flow(c,failed,close,opened,limits)["passed"])
    islands=[]
    for group in components(case,failed,close,opened):
        if case["base"]["slack_bus"] in group:
            continue
        local=[r for r in resources if r["bus_id"] in group]
        best=None
        demand=sum(buses[i]["p_kw"] for i in group)
        if demand<=0:
            continue
        for root in local:
            if not root.get("grid_forming",False):
                continue
            others=[r for r in local if r is not root]
            cap=discharge_limit(root,hours)
            upper=min(demand,sum(discharge_limit(r,hours) for r in local))
            order=sorted(group,key=lambda i:(-weights.get(i,1.),i))
            for j in range(steps,0,-1):
                target=upper*j/steps
                for mode in ("uniform","priority"):
                    left=target
                    fractions={}
                    for i in order:
                        p=buses[i]["p_kw"]
                        fractions[i]=target/demand if mode=="uniform" else (min(1.,left/p) if p>0 else 0.)
                        left=max(0.,left-p*fractions[i])
                    value=sum(buses[i]["p_kw"]*fractions[i]*weights.get(i,1.) for i in group)
                    if best is not None and value<best[0][0]-1e-9:
                        continue
                    for dispatch in product(*(dispatch_options(r,hours,True) for r in others)):
                        c=island_case(case,group,root["bus_id"],fractions)
                        cb={b["bus_id"]:b for b in c["bus"]}
                        for r,(p,q) in zip(others,dispatch):
                            cb[r["bus_id"]]["p_kw"]-=p
                            cb[r["bus_id"]]["q_kvar"]-=q
                        ids={b["branch_id"] for b in c["branch"]}
                        f=list(ids & set(failed)); t1=list(ids & set(close)); o=list(ids & set(opened))
                        e=assess_electrical(c,f,t1,o,limits)
                        if not e["electrical_feasible"]:
                            continue
                        p,q=e["slack_kw"],e["slack_kvar"]
                        if p<0 or p>cap+1e-8 or p*p+q*q>root["s_max_kva"]**2+1e-8:
                            continue
                        key=(value,target,-p-sum(x[0] for x in dispatch))
                        if best is None or key>best[0]:
                            record=dict(root=root["bus_id"],fractions=fractions,served_kw=target,weighted_kw=value,
                                dispatch=[dict(bus_id=r["bus_id"],p_kw=x,soc_final=r["soc_initial"]-x*hours/(r["eta_dis"]*r["energy_kwh"]),q_kvar=y) for r,(x,y) in [(root,(p,q)),*zip(others,dispatch)]])
                            best=(key,record,c,f,t1,o)
        if best:
            _,record,c,f,t1,o=best
            served+=record["served_kw"];score+=record["weighted_kw"]
            islands.append(record)
            if validate:
                checks.append(compare_power_flow(c,f,t1,o,limits)["passed"])
    return dict(actions=list(a),served_kw=served,weighted_kw=score,main_dispatch=main["dispatch"],islands=islands,
                independent_validation=all(checks) if validate else None)

def search(case,failed,limits,resources,hours,budget=2,weights=None,steps=20,method="exact",max_evaluations=100,seed=42,initial=()):
    import random
    if budget<0 or steps<1 or max_evaluations<1 or method not in {"exact","random","greedy"}:
        raise ValueError("Invalid search settings")
    weights=weights or {}
    if any(v<0 for v in weights.values()):
        raise ValueError("Nonnegative weights required")
    started=perf_counter()
    universe=actions(case,failed)
    cache={};best=None;pruned=0;calls=0
    buses={b["bus_id"]:b for b in case["bus"]}
    def visit(a):
        nonlocal best,pruned,calls
        a=tuple(sorted(a))
        if a in cache:
            return cache[a]
        if len(a)>budget or not set(a)<=set(universe):
            return None
        close,opened=split(a)
        t=evaluate_configuration(case,failed,close,opened)
        if not t["topology_feasible"]:
            cache[a]=None;return None
        bound=0.
        for group in components(case,failed,close,opened):
            demand=sum(buses[i]["p_kw"]*weights.get(i,1.) for i in group)
            local=[r for r in resources if r["bus_id"] in group]
            if case["base"]["slack_bus"] in group:
                bound+=demand
            elif any(r.get("grid_forming",False) for r in local):
                bound+=min(demand,sum(discharge_limit(r,hours) for r in local)*max(weights.get(i,1.) for i in group))
        if best is not None and bound<best["weighted_kw"]-1e-8:
            pruned+=1;cache[a]=None;return None
        if method!="exact" and calls>=max_evaluations:
            return None
        calls+=1
        x=evaluate_joint(case,failed,a,limits,resources,hours,weights,steps)
        cache[a]=x
        if x is not None and (best is None or (x["weighted_kw"],x["served_kw"],-len(a))>(best["weighted_kw"],best["served_kw"],-len(best["actions"]))):
            best=x
        return x
    visit(initial);visit(())
    if method=="exact":
        for k in range(budget+1):
            for a in combinations(universe,k):
                visit(a)
    elif method=="random":
        rng=random.Random(seed)
        for _ in range(max_evaluations*20):
            if calls>=max_evaluations:break
            visit(rng.sample(universe,rng.randint(0,min(budget,len(universe)))))
    else:
        for _ in range(budget+2):
            before=tuple(best["actions"]) if best else ()
            for a in universe:
                visit(set(before)|{a})
            for a in before:
                visit(set(before)-{a})
                for b in universe:
                    visit((set(before)-{a})|{b})
            if best is None or tuple(best["actions"])==before or calls>=max_evaluations:break
    return dict(best=best,evaluations=calls,pruned=pruned,unique_candidates=len(cache),runtime_seconds=perf_counter()-started,method=method)
