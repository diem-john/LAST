"""Fixed-topology island screening with one grid-forming reference per island."""
from copy import deepcopy
from grid.multi_action_restoration import evaluate_configuration
from grid.electrical_feasibility import assess_electrical
from grid.bess_dispatch import discharge_limit
from grid.power_flow_validation import compare_power_flow


def components(case, failed, close=(), opened=()):
    if not evaluate_configuration(case,failed,close,opened)["topology_feasible"]:
        raise ValueError("Radial topology required")
    adj={b["bus_id"]:set() for b in case["bus"]}
    for b in case["branch"]:
        i=b["branch_id"]
        if i in close or (b["status"]=="closed" and b["in_service"] and i not in failed and i not in opened):
            a,c=b["from_bus"],b["to_bus"]
            adj[a].add(c)
            adj[c].add(a)
    remaining=set(adj)
    result=[]
    while remaining:
        group={min(remaining)}
        queue=list(group)
        for i in queue:
            for j in sorted(adj[i]-group):
                group.add(j)
                queue.append(j)
        remaining-=group
        result.append(group)
    return result


def island_case(case, group, root, fractions):
    c=deepcopy(case)
    c["base"]["slack_bus"]=root
    c["base"]["slack_voltage_pu"]=1.0
    c["bus"]=[b for b in c["bus"] if b["bus_id"] in group]
    c["branch"]=[b for b in c["branch"] if b["from_bus"] in group and b["to_bus"] in group]
    for b in c["bus"]:
        b["p_kw"]*=fractions[b["bus_id"]]
        b["q_kvar"]*=fractions[b["bus_id"]]
    return c


def screen_islands(case,failed,close,opened,limits,resources,hours,steps=20,validate=False):
    """Uniform fractional load screening; no claim of optimal allocation."""
    if steps<1 or hours<=0:
        raise ValueError("Positive steps and duration required")
    buses={b["bus_id"]:b for b in case["bus"]}
    records=[]
    for group in components(case,failed,close,opened):
        if case["base"]["slack_bus"] in group:
            continue
        best=None
        for r in resources:
            root=r["bus_id"]
            if root not in group or not r.get("grid_forming",False):
                continue
            cap=discharge_limit(r,hours)
            demand=sum(buses[i]["p_kw"] for i in group)
            upper=min(1.,cap/demand) if demand>0 else 1.
            for j in range(steps,0,-1):
                fraction=upper*j/steps
                c=island_case(case,group,root,{i:fraction for i in group})
                ids={b["branch_id"] for b in c["branch"]}
                f=sorted(ids & set(failed)); t=sorted(ids & set(close)); o=sorted(ids & set(opened))
                e=assess_electrical(c,f,t,o,limits)
                if not e["electrical_feasible"]:
                    continue
                p,q=e["slack_kw"],e["slack_kvar"]
                if p<0 or p>cap+1e-8 or p*p+q*q>r["s_max_kva"]**2+1e-8:
                    continue
                served=demand*fraction
                record=dict(buses=sorted(group),root=root,served_kw=served,fraction=fraction,
                            p_kw=p,q_kvar=q,loss_kw=e["loss_kw"],min_voltage_pu=e["min_voltage_pu"],
                            soc_final=r["soc_initial"]-p*hours/(r["eta_dis"]*r["energy_kwh"]))
                if validate:
                    record["independent_validation"]=compare_power_flow(c,f,t,o,limits)["passed"]
                if best is None or served>best["served_kw"]:
                    best=record
                break
        records.append(best if best is not None else dict(buses=sorted(group),root=None,served_kw=0.,fraction=0.))
    return records
