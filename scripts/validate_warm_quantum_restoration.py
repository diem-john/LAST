"""Independently validate stored dispatch, rather than reoptimizing its topology."""
import argparse,json,math
from pathlib import Path
import pandas as pd
from grid.joint_restoration import split
from grid.island_restoration import components,island_case
from grid.bess_dispatch import injected_case,discharge_limit
from grid.power_flow_validation import compare_power_flow
from grid.multi_action_restoration import evaluate_configuration
ROOT=Path(__file__).resolve().parents[1]

def validate(case,failed,limits,resources,solution,budget):
    a=[tuple(x) for x in solution["actions"]]
    close,opened=split(a)
    topo=evaluate_configuration(case,failed,close,opened)
    if len(a)>budget or len(set(a))!=len(a) or not topo["topology_feasible"]:
        return False
    groups=components(case,failed,close,opened)
    main={x["bus_id"]:x for x in solution["main_dispatch"]}
    c,_=injected_case(case,failed,close,opened,resources,
        [(main[r["bus_id"]]["p_kw"],main[r["bus_id"]]["q_kvar"]) for r in resources],1)
    check=compare_power_flow(c,failed,close,opened,limits)
    ok=check["passed"] and check.get("nr_feasible",False)
    served=topo["energized_load_kw"]
    used=set(topo["energized_bus_ids"])
    bus={b["bus_id"]:b for b in case["bus"]}
    from grid.pandapower_reference import reference_power_flow
    for island in solution["islands"]:
        fractions={int(i):v for i,v in island["fractions"].items()}
        group=set(fractions);root=island["root"]
        if group not in groups or used & group or root not in group or any(not 0<=v<=1 for v in fractions.values()):
            return False
        used|=group
        dispatch={x["bus_id"]:x for x in island["dispatch"]}
        local={r["bus_id"]:r for r in resources if r["bus_id"] in group}
        if root not in local or not local[root].get("grid_forming") or root not in dispatch or not dispatch.keys()<=local.keys():
            return False
        c=island_case(case,group,root,fractions)
        for i,d in dispatch.items():
            if i!=root:
                b=next(b for b in c["bus"] if b["bus_id"]==i)
                b["p_kw"]-=d["p_kw"];b["q_kvar"]-=d["q_kvar"]
        ids={b["branch_id"] for b in c["branch"]}
        f=list(ids & set(failed));t=list(ids & set(close));o=list(ids & set(opened))
        check=compare_power_flow(c,f,t,o,limits)
        ok &= check["passed"] and check.get("nr_feasible",False)
        nr=reference_power_flow(c,f,t,o)
        if not nr["converged"]:return False
        for i,d in dispatch.items():
            r=local[i]
            p,q=(nr["slack_kw"],nr["slack_kvar"]) if i==root else (d["p_kw"],d["q_kvar"])
            ok &= abs(p-d["p_kw"])<.001 and abs(q-d["q_kvar"])<.001
            ok &= -1e-6<=p<=discharge_limit(r,1)+1e-6 and p*p+q*q<=r["s_max_kva"]**2+1e-4
            soc=r["soc_initial"]-p/(r["eta_dis"]*r["energy_kwh"])
            ok &= soc>=r["soc_min"]-1e-6 and abs(soc-d["soc_final"])<1e-6
        served+=sum(bus[i]["p_kw"]*v for i,v in fractions.items())
    return bool(ok and math.isclose(served,solution["served_kw"],abs_tol=1e-6,rel_tol=0))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    profiles=json.loads((ROOT/"config/electrical_constraints.json").read_text())
    resources=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
    states=pd.read_csv(ROOT/"reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv").set_index("outage_state_id")
    rows=[];cache={}
    for row in pd.read_csv(a.results).to_dict("records"):
        key=(row["state"],row["profile"],row["budget"],row["solution"])
        if key not in cache:
            failed=json.loads(states.loc[row["state"],"representative_failed_branch_ids"])
            cache[key]=validate(case,failed,profiles[row["profile"]],resources,json.loads(row["solution"]),row["budget"])
        rows.append({**{k:row[k] for k in ("state","profile","budget","seed","method")},"passed":cache[key]})
    a.output.parent.mkdir(parents=True,exist_ok=True)
    df=pd.DataFrame(rows);df.to_csv(a.output,index=False)
    print(df.groupby("method")["passed"].agg(["size","sum"]).to_string())
    print("Unique validation cases:",len(cache))
    if not df["passed"].all():raise SystemExit("Independent validation failures")

if __name__=="__main__":main()
