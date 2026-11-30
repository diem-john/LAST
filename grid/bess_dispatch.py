"""Discharge-only, grid-following storage with constant-PQ injection."""
from copy import deepcopy
from itertools import product
from math import sqrt,isfinite
from grid.multi_action_restoration import evaluate_configuration
from grid.electrical_feasibility import assess_electrical


def discharge_limit(resource,hours):
    r=resource
    if not all(isfinite(float(x)) for x in [hours,*[r[k] for k in ("p_max_kw","energy_kwh","s_max_kva","soc_initial","soc_min","soc_max","eta_dis")]]):
        raise ValueError("Nonfinite storage parameter")
    if not (hours>0 and r["energy_kwh"]>0 and r["p_max_kw"]>0 and r["s_max_kva"]>0
            and 0<=r["soc_min"]<=r["soc_initial"]<=r["soc_max"]<=1 and 0<r["eta_dis"]<=1):
        raise ValueError("Invalid storage parameters")
    return min(r["p_max_kw"],r["s_max_kva"],r["energy_kwh"]*(r["soc_initial"]-r["soc_min"])*r["eta_dis"]/hours)


def injected_case(case,failed,close,opened,resources,dispatch,hours):
    topology=evaluate_configuration(case,failed,close,opened)
    if not topology["topology_feasible"]:
        raise ValueError("Nonradial topology")
    result=deepcopy(case)
    buses={b["bus_id"]:b for b in result["bus"]}
    if len(resources)!=len(dispatch) or len({r["bus_id"] for r in resources})!=len(resources):
        raise ValueError("Invalid resource/dispatch alignment")
    records=[]
    for r,(p,q) in zip(resources,dispatch):
        i=r["bus_id"]
        limit=discharge_limit(r,hours)
        if i not in buses or i==case["base"]["slack_bus"]:
            raise ValueError("Invalid storage bus")
        if not isfinite(p) or not isfinite(q) or p<0 or p>limit+1e-8 or p*p+q*q>r["s_max_kva"]**2+1e-8:
            raise ValueError("Storage dispatch outside capability")
        if i not in topology["energized_bus_ids"] and (p!=0 or q!=0):
            raise ValueError("Grid-following storage cannot energize an island")
        buses[i]["p_kw"]-=p
        buses[i]["q_kvar"]-=q
        records.append(dict(bus_id=i,p_kw=p,q_kvar=q,soc_final=r["soc_initial"]-p*hours/(r["eta_dis"]*r["energy_kwh"])))
    return result,records


def dispatch_options(r,hours,energized):
    if not energized:
        return [(0.,0.)]
    cap=discharge_limit(r,hours)
    return sorted({(p,q) for p in (0.,cap/2,cap)
                   for q in (0.,sqrt(max(0,r["s_max_kva"]**2-p*p))/2,sqrt(max(0,r["s_max_kva"]**2-p*p)))})


def optimize_fixed_topology(case,failed,close,opened,limits,resources,hours):
    t=evaluate_configuration(case,failed,close,opened)
    if not t["topology_feasible"]:
        raise ValueError("Nonradial topology")
    best=None
    evaluated=feasible=0
    for dispatch in product(*(dispatch_options(r,hours,r["bus_id"] in t["energized_bus_ids"]) for r in resources)):
        modified,records=injected_case(case,failed,close,opened,resources,dispatch,hours)
        e=assess_electrical(modified,failed,close,opened,limits)
        evaluated+=1
        if not e["electrical_feasible"]:
            continue
        feasible+=1
        # Fixed topology: gross served demand is invariant. Prefer less discharge,
        # then less reactive injection, then lower losses.
        key=(sum(p for p,q in dispatch),sum(abs(q) for p,q in dispatch),e["loss_kw"])
        if best is None or key<best[0]:
            best=(key,{**t,**e,"dispatch":records})
    return {"evaluated_dispatches":evaluated,"feasible_dispatches":feasible,
            "electrical_feasible":False,"status":"no_feasible_sample"} if best is None else {
            **best[1],"evaluated_dispatches":evaluated,"feasible_dispatches":feasible,"status":"best_sampled_dispatch"}
